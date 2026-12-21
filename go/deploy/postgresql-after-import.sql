-- Go 服务部署到 PostgreSQL 时由部署方执行的序列校准（go/AGENTS.md 第 13 节）。根 SQL 保持 Java 原样，服务启动不改库、
-- 不执行本脚本。只前移序列、不改数据，可重复执行：序列的下一个值已大于各表已用的编号时什么都不改（不回退已超前的序列）。
--
-- 何时执行：
--   1. 独立导入根 sql/postgresql/ruoyi-vue-pro.sql 之后、首次经接口创建租户之前。原样脚本的 system_tenant_seq 从 167
--      开始，而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色（system_tenant 只到 166），首次创建租户
--      取到 167 报「已经存在名为【租户管理员】的角色」（1_002_002_001，同 Java），事务回滚、序列照样前移。执行后第一次
--      创建即取 173。
--   2. 库里有修订前的 Go 写过的刷新令牌（按表名取 system_oauth2_refresh_token_seq，编号可能越过 Java 与现版共用的
--      system_oauth2_access_token_seq）时，部署现版之前。
--
-- 执行前提（不满足时「只前移」不成立）：导入或升级已提交；所有会从这两条序列取号、建租户或写带 tenant_id 表的程序
-- （本服务的全部实例、Java 及其它实现、迁移任务）都已停止并断开数据库连接，执行期间没有并发取号与写入。脚本先读各表
-- 的最大编号、再按需 setval，两步之间不是原子的比较并更新，setval 立即生效且不随事务回滚。根 SQL 的序列是默认的
-- CACHE 1，若改大了，旧会话预取的编号在 setval 之后仍会发出，必须先断开这些连接。
--
-- 账号与 schema：search_path 指向导入的业务 schema（脚本扫描 current_schema() 里的表），账号要看得到这些表的全部行：
-- 能读 system_tenant 与两张令牌表的 id 列、全部带 tenant_id 的业务表的 tenant_id 列，这些表上的行级安全策略不过滤这个
-- 账号；对两条序列有 SELECT 与 UPDATE 权限。候选表从 pg_catalog 列出（对所有账号可见），不用 information_schema：后者只
-- 列出账号有权限的表与列，读不到的自定义业务表会从候选里消失、被静默跳过。
--
-- 预检（第一段，在改动任何序列之前）：逐项核对上面的权限与可见性，有一项不满足就列出全部问题报错退出，两条序列都不动。
-- 行级安全策略：表启用了策略（relrowsecurity）时，除超级用户、带 BYPASSRLS 的账号与未 FORCE 时的表所有者外，查询只返回
-- 策略放行的行——有 SELECT 权限也看不全，MAX 取到的是可见部分的最大值，校准会落后而核对同样被过滤、照报成功（afacc0e
-- 独立实跑：策略只放行 tenant_id=101 时漏掉所有者可见的 9001，自检报 next=173）。脚本不关闭、不绕过策略（不改表、不
-- SET row_security），由部署方换用能看到全部行的账号执行：表的所有者（表未 FORCE ROW LEVEL SECURITY）、超级用户，或授予
-- BYPASSRLS 的部署账号。
--
-- 失败与重跑：预检通过后才依次推进租户序列、令牌序列；setval 立即生效、不随事务回滚，若在两段之间失败（如连接中断），
-- 第一条序列可能已经前移而第二条没有（afacc0e 实跑：预检加入前令牌序列缺 UPDATE 时租户序列已推到 9001）。两条序列分开
-- 核对——
--   SELECT last_value, is_called FROM system_tenant_seq;              -- 对照 system_tenant 与各表 tenant_id 的最大值
--   SELECT last_value, is_called FROM system_oauth2_access_token_seq; -- 对照两张令牌表 id 的最大值
-- ——修好原因后完整重跑本脚本：已前移的序列不会回退或重复前移，末尾的核对按同一候选重扫，两条都要通过。
--
-- 执行：psql -X -v ON_ERROR_STOP=1 -d <库名> -f go/deploy/postgresql-after-import.sql
-- （e2e/go/run.sh --db postgresql 在导入后、启动服务前执行同一文件；e2e/go/test_tenant_sequence.py 核对原样导入与执行后的结果。）

\set ON_ERROR_STOP on

-- 预检：账号看得到全部候选表的全部行、能改两条序列，否则报错退出（不改任何序列）。候选同下面两段：当前 schema 里带
-- 整数 tenant_id 列的普通表与分区表的父表（分区经父表读取，只有父表的策略生效），另加 system_tenant 与两张令牌表的 id 列。
DO $$
DECLARE
  r record;
  problems text[] := ARRAY[]::text[];
  item text;
BEGIN
  FOREACH item IN ARRAY ARRAY['system_tenant', 'system_oauth2_access_token', 'system_oauth2_refresh_token'] LOOP
    IF to_regclass(format('%I.%I', current_schema(), item)) IS NULL THEN
      problems := problems || format('当前 schema（%s）里没有表 %s', current_schema(), item);
    END IF;
  END LOOP;
  -- 当前 schema 内的分区只能经同 schema 的根表计入。根表在别处时中止，避免漏算或误读其它业务库的数据。
  FOR r IN SELECT c.relname AS name, root.oid::regclass AS parent
           FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           JOIN pg_catalog.pg_class root ON root.oid = pg_catalog.pg_partition_root(c.oid)
           WHERE n.nspname = current_schema() AND c.relispartition AND root.relnamespace <> n.oid
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype) LOOP
    problems := problems || format('分区 %s 的根表 %s 不在当前 schema，无法校准租户序列', r.name, r.parent);
  END LOOP;
  FOR r IN SELECT c.oid AS rel, CAST(c.relname AS text) AS name,
                  EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
                          WHERE a.attrelid = c.oid AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
                            AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)) AS tenant_column,
                  c.relname IN ('system_tenant', 'system_oauth2_access_token', 'system_oauth2_refresh_token') AS id_column,
                  c.relrowsecurity AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles
                                                   WHERE rolname = current_user AND (rolsuper OR rolbypassrls))
                    AND (c.relforcerowsecurity OR NOT pg_has_role(current_user, c.relowner, 'USAGE')) AS filtered
           FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND NOT c.relispartition
           ORDER BY 2 LOOP
    CONTINUE WHEN NOT (r.tenant_column OR r.id_column);
    IF r.id_column AND NOT has_column_privilege(r.rel, 'id', 'SELECT') THEN
      problems := problems || format('表 %s 的 id 列不能读（缺 SELECT 权限）', r.name);
    END IF;
    IF r.tenant_column AND NOT has_column_privilege(r.rel, 'tenant_id', 'SELECT') THEN
      problems := problems || format('表 %s 的 tenant_id 列不能读（缺 SELECT 权限）', r.name);
    END IF;
    IF r.filtered THEN
      problems := problems || format('表 %s 启用了行级安全策略，当前账号只看得到策略放行的行', r.name);
    END IF;
  END LOOP;
  FOREACH item IN ARRAY ARRAY['system_tenant_seq', 'system_oauth2_access_token_seq'] LOOP
    IF to_regclass(format('%I.%I', current_schema(), item)) IS NULL THEN
      problems := problems || format('当前 schema（%s）里没有序列 %s', current_schema(), item);
    ELSE
      IF NOT has_sequence_privilege(to_regclass(format('%I.%I', current_schema(), item)), 'SELECT') THEN
        problems := problems || format('序列 %s 缺 SELECT 权限', item);
      END IF;
      IF NOT has_sequence_privilege(to_regclass(format('%I.%I', current_schema(), item)), 'UPDATE') THEN
        problems := problems || format('序列 %s 缺 UPDATE 权限', item);
      END IF;
    END IF;
  END LOOP;
  IF cardinality(problems) > 0 THEN
    RAISE EXCEPTION '部署账号 % 看不到完整的行集或改不了序列，未改动任何序列：%', current_user, array_to_string(problems, '；')
      USING HINT = '授予缺少的权限；启用了行级安全策略的表，改用表的所有者（未 FORCE 时）、超级用户或带 BYPASSRLS 的账号执行，'
                   '不要为此关闭策略。修好后完整重跑本脚本。';
  END IF;
END
$$;

-- 租户序列：推到 system_tenant 与当前 schema 表里整数 tenant_id 列已用的最大编号。候选为普通表与分区表的父表
-- （分区随父表一起读），列未删除、类型为 int8/int4/int2。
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

-- 令牌序列：刷新令牌与访问令牌都从 system_oauth2_access_token_seq 取主键（Java 9be291b8 两个 DO 的 @KeySequence，
-- Go db.sequenceOverrides）。条件同 go/AGENTS.md 第 13 节的三参数 setval 语句：从未取号且表为空时保持原状。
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
