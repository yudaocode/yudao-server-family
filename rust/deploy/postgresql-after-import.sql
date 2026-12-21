-- Rust 服务部署到 PostgreSQL 时由部署方执行的序列初始化（rust/AGENTS.md 第 8 节）。根 SQL 保持 Java 原样，服务启动只读检查、
-- 不执行本脚本。只前移序列、不改数据，可重复执行：序列的下一个值已大于各表已用的编号时什么都不改。
--
-- 何时执行：
--   1. 导入根 sql/postgresql/ruoyi-vue-pro.sql 之后、首次经接口创建租户之前。原样脚本的 system_tenant_seq 从 167 开始，
--      而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色（system_tenant 只到 166），首次创建租户取到 167
--      报「已经存在名为【租户管理员】的角色」（1_002_002_001，同 Java），事务回滚、序列照样前移。执行后第一次创建即取 173。
--   2. 从 456d65b 之前的 Rust 版本升级时（启动报 system_oauth2_access_token_seq 落后）。早先 Rust 给刷新令牌按表名取
--      system_oauth2_refresh_token_seq，刷新令牌编号可能越过 Java 与现版共用的 system_oauth2_access_token_seq。
--
-- 执行前提（不满足时「只前移」不成立）：导入或升级已提交；所有会从这两条序列取号、建租户或写带 tenant_id 表的程序
-- （本服务新旧版本的全部实例、Java 及其它实现、迁移任务）都已停止并断开数据库连接，执行期间没有并发取号与写入。
-- 脚本先读各表的最大编号、再按需 setval，两步之间不是原子的比较并更新，setval 立即生效且不随事务回滚；执行期间若有
-- 其它会话取号，序列可能被推回到已发出的编号之下。根 SQL 的序列是默认的 CACHE 1，若改大了，旧会话预取的编号在
-- setval 之后仍会发出，必须先断开这些连接。
--
-- 账号与 schema：search_path 指向导入的业务 schema（脚本扫描 current_schema() 里的表），账号能读 system_tenant、两张
-- 令牌表及全部带 tenant_id 的业务表的全部行，对两条序列有 SELECT 与 UPDATE 权限（服务运行用的最小权限账号只需 USAGE，
-- 不必用它执行本脚本）。候选表从 pg_catalog 列出（对所有账号可见），不用 information_schema：后者只列出账号
-- 有权限的表与列，没有 SELECT 的自定义业务表会从候选里消失、被静默跳过。
--
-- 证明读到了全部行，否则不改任何序列、报错退出：
--   * 读不到的表（整表或 tenant_id、id 列没有 SELECT）在取最大编号时报 permission denied；
--   * 行级安全策略对执行账号生效的表（row_security_active 为真：启用了 RLS，账号不是表的所有者或表设了 FORCE，且
--     账号没有 BYPASSRLS）只返回策略允许的行，最大编号可能偏小，执行前即报错，列出这些表。脚本不关闭、不绕过策略，
--     改用不受策略限制的账号执行（表的所有者且未 FORCE，或 BYPASSRLS 账号），或由所有者调整策略；
--   * 需要前移的序列缺 UPDATE 权限时，在任何 setval 之前报错（两条序列的读取与前移在同一段里，先全部读完、检查完
--     再前移，不会只推进其中一条）。
-- 末尾的核对按同一候选重扫（同样先查行级安全），序列仍落后时报错。
--
-- 执行：psql -X -v ON_ERROR_STOP=1 -d <库名> -f rust/deploy/postgresql-after-import.sql
-- （e2e/rust/run.sh 与 rust/server/tests/common 在导入后执行同一文件。）

-- 前移：租户序列推到 system_tenant 与当前 schema 表里整数 tenant_id 列已用的最大编号（候选为普通表与分区表的父表，
-- 分区随父表一起读，列未删除、类型为 int8/int4/int2；pg_catalog 不按账号权限过滤）；令牌序列推到两张令牌表已用的
-- 最大主键（刷新令牌与访问令牌都从 system_oauth2_access_token_seq 取主键，Java 9be291b8 两个 DO 的 @KeySequence）。
DO $$
DECLARE
  t record;
  m bigint;
  hidden text[] := '{}';
  missing text[] := '{}';
  tenant_used bigint;
  token_used bigint;
  tenant_seq record;
  token_seq record;
  tenant_behind boolean;
  token_behind boolean;
BEGIN
  -- 当前 schema 内的分区只能经同 schema 的根表计入。根表在别处时中止，避免漏算或误读其它业务库的数据。
  FOR t IN SELECT c.relname AS name, root.oid::regclass AS parent
           FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           JOIN pg_catalog.pg_class root ON root.oid = pg_catalog.pg_partition_root(c.oid)
           WHERE n.nspname = current_schema() AND c.relispartition AND root.relnamespace <> n.oid
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype) LOOP
    RAISE EXCEPTION '分区 % 的根表 % 不在当前 schema，无法校准租户序列', t.name, t.parent;
  END LOOP;

  -- 1. 行级安全：任何一张要读的表对当前账号启用了策略，就无法确认读到了全部行
  FOR t IN SELECT c.oid, CAST(c.relname AS text) AS relname FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND NOT c.relispartition
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
           UNION
           SELECT c.oid, CAST(c.relname AS text) FROM pg_catalog.pg_class c
           WHERE c.oid IN ('system_tenant'::regclass, 'system_oauth2_access_token'::regclass,
                           'system_oauth2_refresh_token'::regclass)
           ORDER BY 2 LOOP
    IF row_security_active(t.oid) THEN
      hidden := hidden || t.relname;
    END IF;
  END LOOP;
  IF cardinality(hidden) > 0 THEN
    RAISE EXCEPTION '行级安全策略对当前账号生效，读不到全部行、无法确认已用的编号：%；未改动任何序列', array_to_string(hidden, ', ')
      USING HINT = '用不受这些策略限制的账号执行（表的所有者且未设 FORCE ROW LEVEL SECURITY，或有 BYPASSRLS 属性的账号），本脚本不关闭也不绕过策略';
  END IF;

  -- 2. 读已用编号与序列状态（读不到的表报 permission denied）
  SELECT COALESCE(MAX(id), 0) INTO tenant_used FROM system_tenant;
  FOR t IN SELECT CAST(c.relname AS text) AS relname FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND NOT c.relispartition
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
           ORDER BY 1 LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I', t.relname) INTO m;
    tenant_used := GREATEST(tenant_used, m);
  END LOOP;
  token_used := GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token),
                         (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token));
  SELECT last_value, is_called INTO tenant_seq FROM system_tenant_seq;
  SELECT last_value, is_called INTO token_seq FROM system_oauth2_access_token_seq;
  -- 下一次取号：is_called 为真时 last_value + 1，否则 last_value 本身；不大于已用的编号时才推进
  tenant_behind := tenant_seq.last_value < tenant_used
    OR (tenant_seq.last_value = tenant_used AND NOT tenant_seq.is_called);
  token_behind := token_seq.last_value < token_used
    OR (token_seq.last_value = token_used AND NOT token_seq.is_called);

  -- 3. 要前移的序列都能改，才开始改
  IF tenant_behind AND NOT has_sequence_privilege('system_tenant_seq', 'UPDATE') THEN
    missing := missing || 'system_tenant_seq'::text;
  END IF;
  IF token_behind AND NOT has_sequence_privilege('system_oauth2_access_token_seq', 'UPDATE') THEN
    missing := missing || 'system_oauth2_access_token_seq'::text;
  END IF;
  IF cardinality(missing) > 0 THEN
    RAISE EXCEPTION '当前账号对要前移的序列没有 UPDATE 权限：%；未改动任何序列', array_to_string(missing, ', ')
      USING HINT = '授予两条序列的 SELECT、UPDATE 后重新执行';
  END IF;

  -- 4. 前移
  IF tenant_behind THEN
    PERFORM setval('system_tenant_seq', tenant_used);
  END IF;
  IF token_behind THEN
    PERFORM setval('system_oauth2_access_token_seq', token_used);
  END IF;
END
$$;

-- 核对：按与上面相同的候选重扫，两条序列的下一个值都应大于已用编号，否则报错退出（ON_ERROR_STOP）。
-- 结果以 NOTICE 输出：原样导入执行后租户一行为 next=173 used=172。
DO $$
DECLARE
  t record;
  m bigint;
  hidden text[] := '{}';
  used bigint;
  next_value bigint;
  s record;
BEGIN
  FOR t IN SELECT c.oid, CAST(c.relname AS text) AS relname FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND NOT c.relispartition
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
           UNION
           SELECT c.oid, CAST(c.relname AS text) FROM pg_catalog.pg_class c
           WHERE c.oid IN ('system_tenant'::regclass, 'system_oauth2_access_token'::regclass,
                           'system_oauth2_refresh_token'::regclass)
           ORDER BY 2 LOOP
    IF row_security_active(t.oid) THEN
      hidden := hidden || t.relname;
    END IF;
  END LOOP;
  IF cardinality(hidden) > 0 THEN
    RAISE EXCEPTION '行级安全策略对当前账号生效，读不到全部行、无法核对已用的编号：%', array_to_string(hidden, ', ');
  END IF;

  SELECT COALESCE(MAX(id), 0) INTO used FROM system_tenant;
  FOR t IN SELECT CAST(c.relname AS text) AS relname FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND NOT c.relispartition
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
           ORDER BY 1 LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I', t.relname) INTO m;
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
