-- Python 服务部署到 PostgreSQL 时由部署方执行的序列初始化（python/AGENTS.md 第 13 节「PostgreSQL 主库的部署步骤」）。
-- 根 SQL 保持 Java 原样，服务启动不读写序列、不执行本脚本。只前移序列、不改数据，可重复执行：序列的下一个值已大于
-- 各表已用的编号时什么都不改，已超前的序列不回退。正文同已验证的 rust/deploy、go/deploy 的同名脚本。
--
-- 何时执行：
--   1. 导入根 sql/postgresql/ruoyi-vue-pro.sql 之后、首次经接口创建租户之前。原样脚本的 system_tenant_seq 从 167 开始
--      （last_value 167、is_called f），而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色（system_tenant
--      只到 166）；首次创建租户取到 167，在新租户下查重角色报 1_002_002_001「已经存在名为【租户管理员】的角色」（同 Java），
--      整笔回滚、序列照样前移（03ec584 独立验收原样导入实测首次创建 167 失败，执行同样的推进后创建 173 成功）。
--   2. 修订前按表名取 system_oauth2_refresh_token_seq 的 Python（或其它实现的旧版本）写过刷新令牌的库：Java 9be291b 的
--      刷新令牌与访问令牌都取 system_oauth2_access_token_seq（第 13 节「System OAuth2 管理的差异」），刷新令牌编号可能
--      越过访问令牌序列。原样导入或只由 Java 写过的库不变。
--
-- 执行前提（不满足时「只前移」不成立）：导入或升级已提交；所有会从这两条序列取号、建租户或写带 tenant_id 表的程序
-- （本服务新旧版本的全部实例、Java 及其它实现、迁移任务）都已停止并断开数据库连接，执行期间没有并发取号与写入。
-- 脚本先读各表的最大编号、再按需 setval，两步之间不是原子的比较并更新，setval 立即生效且不随事务回滚。根 SQL 的序列
-- 是默认的 CACHE 1，若改大了，旧会话预取的编号在 setval 之后仍会发出，必须先断开这些连接。
--
-- 账号与 schema：新开 psql -X 会话，search_path 的第一个可用 schema 是导入的业务 schema（脚本扫描 current_schema()
-- 里的表，表与序列都是不带 schema 的名称）。执行账号是部署（运维）角色，要能读 system_tenant、两张令牌表及全部带
-- tenant_id 的业务表（开了行级安全的表要用表所有者、BYPASSRLS 角色或超级用户；根 SQL 没有开），对两条序列有 SELECT
-- 与 UPDATE；服务运行用的业务账号不需要这些权限。候选表从 pg_catalog 列出（对所有账号可见），不用 information_schema：
-- 后者只列出账号有权限的表与列，没有 SELECT 的自定义业务表会从候选里消失、被静默跳过。读不到的表在取最大编号时报
-- permission denied、脚本退出，不会跳过；末尾的核对按同一候选重扫，序列仍落后时报错。
--
-- 执行：psql -X -v ON_ERROR_STOP=1 -d <库名> -f python/deploy/postgresql-after-import.sql
-- （e2e/python/run.sh --db postgresql 在导入后、启动服务前执行同一文件；e2e/python/test_tenant_sequence.py 与
-- python/tests/integration/test_tenant_sequence.py 核对原样导入与执行后的结果。）

-- 租户序列：推到 system_tenant 与当前 schema 表里整数 tenant_id 列已用的最大编号。候选为普通表与分区表的父表
-- （分区随父表一起读），列未删除、类型为 int8/int4/int2；pg_catalog 不按账号权限过滤。
DO $$
DECLARE
  t text;
  m bigint;
  used bigint;
  s record;
BEGIN
  SELECT COALESCE(MAX(id), 0) INTO used FROM system_tenant;
  FOR t IN SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND NOT c.relispartition
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
           ORDER BY 1 LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I', t) INTO m;
    used := GREATEST(used, m);
  END LOOP;
  SELECT last_value, is_called INTO s FROM system_tenant_seq;
  -- 下一次取号：is_called 为真时 last_value + 1，否则 last_value 本身；不大于已用的编号时才推进
  IF s.last_value < used OR (s.last_value = used AND NOT s.is_called) THEN
    PERFORM setval('system_tenant_seq', used);
  END IF;
END
$$;

-- 令牌序列：刷新令牌与访问令牌都从 system_oauth2_access_token_seq 取主键（Java 9be291b8 两个 DO 的 @KeySequence）。
-- 从未取号且两张表为空时保持原状（下一次仍取 1，不跳号）。
DO $$
DECLARE
  used bigint;
  s record;
BEGIN
  used := GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token),
                   (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token));
  SELECT last_value, is_called INTO s FROM system_oauth2_access_token_seq;
  IF s.last_value < used OR (s.last_value = used AND NOT s.is_called) THEN
    PERFORM setval('system_oauth2_access_token_seq', used);
  END IF;
END
$$;

-- 核对：按与上面相同的候选重扫，两条序列的下一个值都应大于已用编号，否则报错退出（ON_ERROR_STOP）。
-- 结果以 NOTICE 输出：原样导入执行后租户一行为 next=173 used=172。
DO $$
DECLARE
  t text;
  m bigint;
  used bigint;
  next_value bigint;
  s record;
BEGIN
  SELECT COALESCE(MAX(id), 0) INTO used FROM system_tenant;
  FOR t IN SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND NOT c.relispartition
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
           ORDER BY 1 LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I', t) INTO m;
    used := GREATEST(used, m);
  END LOOP;
  SELECT last_value, is_called INTO s FROM system_tenant_seq;
  next_value := CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END;
  RAISE NOTICE 'system_tenant_seq next=% used=%', next_value, used;
  IF next_value <= used THEN
    RAISE EXCEPTION 'system_tenant_seq 的下一个值 % 不大于已用的租户编号 %', next_value, used;
  END IF;

  used := GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token),
                   (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token));
  SELECT last_value, is_called INTO s FROM system_oauth2_access_token_seq;
  next_value := CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END;
  RAISE NOTICE 'system_oauth2_access_token_seq next=% used=%', next_value, used;
  IF next_value <= used THEN
    RAISE EXCEPTION 'system_oauth2_access_token_seq 的下一个值 % 不大于已用的令牌编号 %', next_value, used;
  END IF;
END
$$;
