-- PHP 服务部署到 PostgreSQL 时由部署方执行的序列校准（php/AGENTS.md 第 13 节「PostgreSQL 主业务库」）。根 SQL 保持 Java
-- 原样，服务不执行本脚本、不改序列（启动与 `php think yudao:db-check` 只读检查）。只前移序列、不改数据，可重复执行：
-- 序列的下一个值已大于已用的编号时什么都不改。部署脚本与 SequenceCheck 按当前 schema 的租户编号校准。
--
-- 何时执行：
--   1. 导入根 sql/postgresql/ruoyi-vue-pro.sql 之后、首次经接口创建租户之前。原样脚本的 system_tenant_seq 从 167 开始，
--      而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色（system_tenant 只到 166），首次创建租户取到 167
--      报「已经存在名为【租户管理员】的角色」（1_002_002_001），事务回滚、序列照样前移。固定 Java 9be291b8 在同一份原样
--      脚本上实测同样回滚（属于部署前提，不是 PHP 的差异）。执行后第一次创建取 173。
--   2. 接续已有数据时（Java 或其它实现写过的库、迁移或只导数据不带序列状态的恢复），已用的编号可能越过序列：租户编号
--      越过 system_tenant_seq，或两张令牌表的主键越过 system_oauth2_access_token_seq（Java 9be291b8 的 OAuth2AccessTokenDO、
--      OAuth2RefreshTokenDO 都标 @KeySequence("system_oauth2_access_token_seq")，PHP 同样如此）。越过时第一次写入撞主键，
--      执行后接着已用的最大编号往后取。
--
-- 执行前提（不满足时「只前移」不成立）：导入或迁移已提交；所有会从这两条序列取号、建租户或写带 tenant_id 表的程序
-- （本服务的 FPM、调度进程与执行进程、网关，Java 及其它实现、迁移任务）都已停止并断开数据库连接，执行期间没有并发取号
-- 与写入。脚本先读各表的最大编号、再按需 setval，两步之间不是原子的比较并更新，setval 立即生效且不随事务回滚。根 SQL 的
-- 序列是默认的 CACHE 1，若改大了，旧会话预取的编号在 setval 之后仍会发出，必须先断开这些连接。
--
-- 账号与 schema：用部署（运维）账号执行，不用服务运行账号。search_path 指向导入的业务 schema（脚本扫描 current_schema()
-- 里的表），账号要有该 schema 的 USAGE、system_tenant 与两张令牌表及全部带 tenant_id 的业务表的 SELECT、两条序列的
-- SELECT 与 UPDATE（setval 要 UPDATE）。候选表从 pg_catalog 列出（对所有账号可见），不用 information_schema：后者只列出
-- 账号有权限的表与列，没有 SELECT 的自定义业务表会被静默跳过。读不到的表在取最大编号时报 permission denied、脚本退出，
-- 不会跳过；末尾的核对按同一候选重扫，序列仍落后时报错。
-- 行级安全：候选表对执行账号启用了行级安全时，MAX 只看到策略放行的行，序列会被推到偏小的值、脚本却正常结束（复核 5cf1aca
-- 实测：只见 101 的账号校准到 173，整库实际要 9002）。所以脚本开头 SET row_security = off：受策略影响的查询改为报错
-- （query would be affected by row-level security policy），ON_ERROR_STOP 下脚本退出、序列不动；表的属主（没有 FORCE
-- ROW LEVEL SECURITY 时）、BYPASSRLS 账号与超级用户不受影响，照常执行。报这个错时换用这类账号执行。
--
-- 执行：psql -X -v ON_ERROR_STOP=1 -d <库名> -f php/deploy/postgresql-after-import.sql
-- 结果以 NOTICE 输出：原样导入执行后为 system_tenant_seq next=173 used=172。
-- （e2e/php/run.sh --db postgresql 在导入后执行同一文件，--raw-import 时不执行、保留原样导入的序列。）

-- 读不全的表直接报错，不按可见的行校准（见上「行级安全」）
\set ON_ERROR_STOP on
SET row_security = off;

-- 步长：只支持根 SQL 的默认步长 1。下面的推进与核对都按「下一个值 = last_value + 1」计算，步长不是 1 时（如 5、-1）核对
-- 结论与实际 nextval 不符，可能确认成功后仍取到已有编号（33144e8 PHP 执行清单 R1-NEON-04 实测）。改过步长的库先恢复为 1
-- （ALTER SEQUENCE ... INCREMENT BY 1）再执行本脚本；这里在任何 setval 之前拒绝，序列不动。`yudao:db-check` 同样按未判断报告。
DO $$
DECLARE
  s record;
  item text;
BEGIN
  -- 名称能沿 search_path 解析到其它 schema 时，固定表和 tenant_id 候选会错位。写序列前先确认二者在同一处。
  FOREACH item IN ARRAY ARRAY['system_tenant', 'system_oauth2_access_token', 'system_oauth2_refresh_token',
                              'system_tenant_seq', 'system_oauth2_access_token_seq'] LOOP
    IF current_schema() IS NULL OR to_regclass(format('%I.%I', current_schema(), item)) IS NULL THEN
      RAISE EXCEPTION '当前 schema（%）里没有 %，请将业务 schema 放在 search_path 首位', current_schema(), item;
    END IF;
  END LOOP;
  FOR s IN SELECT CAST(c.relname AS text) AS name, q.seqincrement AS step FROM pg_catalog.pg_sequence q
           JOIN pg_catalog.pg_class c ON c.oid = q.seqrelid
           WHERE q.seqrelid IN (to_regclass('system_tenant_seq'), to_regclass('system_oauth2_access_token_seq')) LOOP
    IF s.step <> 1 THEN
      RAISE EXCEPTION '序列 % 的步长是 %，本脚本只支持步长 1，请先 ALTER SEQUENCE % INCREMENT BY 1', s.name, s.step, s.name;
    END IF;
  END LOOP;
END
$$;

-- 租户序列：推到 system_tenant 与当前 schema 表里整数 tenant_id 列已用的最大编号。本 schema 的分区既可能挂在本地根表下，也可能
-- 挂在其它 schema 的根表下。后者直接读本地分区，只读本地根表会漏算。
DO $$
DECLARE
  t text;
  m bigint;
  used bigint;
  token_used bigint;
  s record;
  token_state record;
  tenant_behind boolean;
  token_behind boolean;
BEGIN
  SELECT COALESCE(MAX(id), 0) INTO used FROM system_tenant;
  FOR t IN SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND (NOT c.relispartition
             OR (SELECT root.relnamespace FROM pg_catalog.pg_class root WHERE root.oid = pg_catalog.pg_partition_root(c.oid)) <> n.oid)
             AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
             AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
           ORDER BY 1 LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I', t) INTO m;
    used := GREATEST(used, m);
  END LOOP;
  SELECT last_value, is_called INTO s FROM system_tenant_seq;
  -- 刷新令牌与访问令牌共用主键序列。setval 不受事务回滚保护，先读全两边的状态并核对两条序列的推进权限。
  token_used := GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token),
                         (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token));
  SELECT last_value, is_called INTO token_state FROM system_oauth2_access_token_seq;
  tenant_behind := s.last_value < used OR (s.last_value = used AND NOT s.is_called);
  token_behind := token_state.last_value < token_used OR (token_state.last_value = token_used AND NOT token_state.is_called);
  IF tenant_behind AND NOT has_sequence_privilege('system_tenant_seq', 'UPDATE') THEN
    RAISE EXCEPTION '当前账号没有 system_tenant_seq 的 UPDATE 权限';
  END IF;
  IF token_behind AND NOT has_sequence_privilege('system_oauth2_access_token_seq', 'UPDATE') THEN
    RAISE EXCEPTION '当前账号没有 system_oauth2_access_token_seq 的 UPDATE 权限';
  END IF;
  IF tenant_behind THEN
    PERFORM setval('system_tenant_seq', used);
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
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND (NOT c.relispartition
             OR (SELECT root.relnamespace FROM pg_catalog.pg_class root WHERE root.oid = pg_catalog.pg_partition_root(c.oid)) <> n.oid)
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
