-- Node.js 服务部署到 PostgreSQL 时由部署方执行的序列校准（nodejs/AGENTS.md 第 6 节「PostgreSQL 部署」）。根 SQL 保持 Java
-- 原样，服务不执行本脚本、不改序列。只前移序列、不改数据，可重复执行：序列的下一个值已大于已用的编号时什么都不改。
--
-- 何时执行：
--   1. 导入根 sql/postgresql/ruoyi-vue-pro.sql 之后、首次经接口创建租户之前。原样脚本的 system_tenant_seq 从 167 开始，
--      而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色（system_tenant 只到 166），首次创建租户取到 167
--      报「已经存在名为【租户管理员】的角色」（1_002_002_001，Java 用同一序列，按源码同样如此），事务回滚、序列照样前移。
--      执行后第一次创建取 173。
--   2. 接续已有数据时（Java 或其它实现写过的库、迁移或只导数据不带序列状态的恢复），已用的编号可能越过序列：租户编号
--      越过 system_tenant_seq，或两张令牌表的主键越过 system_oauth2_access_token_seq（Java 9be291b8 的 OAuth2AccessTokenDO、
--      OAuth2RefreshTokenDO 都标 @KeySequence("system_oauth2_access_token_seq")，刷新令牌不取 system_oauth2_refresh_token_seq）。
--      越过时第一次写入撞主键（系统异常），执行后接着已用的最大编号往后取。Java 自己按同一序列写入的库不会越过，执行时不改。
--
-- 执行前提（不满足时「只前移」不成立）：导入或迁移已提交；所有会从这两条序列取号、建租户或写带 tenant_id 表的程序
-- （本服务的全部实例、Java 及其它实现、迁移任务）都已停止并断开数据库连接，执行期间没有并发取号与写入。脚本先读各表的
-- 最大编号、再按需 setval，两步之间不是原子的比较并更新，setval 立即生效且不随事务回滚。根 SQL 的序列是默认的 CACHE 1，
-- 若改大了，旧会话预取的编号在 setval 之后仍会发出，必须先断开这些连接。
--
-- 账号与 schema：用部署（运维）账号执行，不用服务运行账号。search_path 指向导入的业务 schema（脚本只扫描、读写
-- current_schema() 里的表与序列，全部带 schema 限定；system_tenant、两张令牌表与两条序列不在其中时报错退出，不改序列），账号要有该 schema 的 USAGE、system_tenant 与两张令牌表及全部带 tenant_id 的业务表的 SELECT、两条序列的
-- SELECT 与 UPDATE（setval 要 UPDATE），并且能看到这些表的全部行（见下面「行级安全」）。服务运行账号只需业务表的
-- SELECT、INSERT、UPDATE、DELETE 与序列的 USAGE（nextval），用它执行本脚本时报缺少序列权限，序列不变。候选表从
-- pg_catalog 列出（对所有账号可见），不用 information_schema：后者只列出账号有权限的表与列，没有 SELECT 的自定义业务表
-- 会被静默跳过。读不到的表在取最大编号时报 permission denied、脚本退出，不会跳过。
--
-- 行级安全（RLS）：账号对某张候选表受 RLS 策略约束时，MAX 只算策略放行的行，高位编号被隐藏，序列推不到位却照样成功。
-- 脚本不关闭、不绕过 RLS：先用 row_security_active 列出对当前账号生效 RLS 的候选表，有就报错退出；再把本事务的
-- row_security 设为 off（同 pg_dump 的做法：受策略过滤的查询改为报错，而不是返回部分行；它对超级用户、BYPASSRLS 账号与
-- 未设 FORCE ROW LEVEL SECURITY 的表所有者本来就不生效）。要用能看到全部行的部署账号执行：这些表的所有者（表未设
-- FORCE），或由 DBA 授予 BYPASSRLS 的账号。
--
-- 一次读完再推进：全部候选表的最大编号与两条序列的权限都检查通过之后，才对两条序列 setval；任一读取或检查失败时两条
-- 序列都不改（修订前按租户、令牌分两段执行，令牌段缺权限时租户序列已经前移）。setval 本身不随事务回滚，两次 setval 之间
-- 若第二次失败（如执行中途被撤销权限），第一条已前移；补齐条件后重新执行即可，已前移的不会再动。
--
-- 执行：psql -X -v ON_ERROR_STOP=1 -d <库名> -f nodejs/scripts/postgresql-after-import.sql
-- （e2e/nodejs/run.sh --db postgresql 与 scripts/integration.sh --db postgresql 在导入后执行同一文件。）
--
-- 结果以 NOTICE 输出两行 next、used：原样导入执行后租户一行为 next=173 used=172。末尾按同一候选重扫核对，序列的下一个
-- 值不大于已用编号时报错退出。
DO $$
DECLARE
  schema_name text := current_schema();
  tenant_tables text[];
  hidden text;
  missing text;
  absent text;
  t text;
  m bigint;
  pass int;
  tenant_used bigint;
  token_used bigint;
  tenant_next bigint;
  token_next bigint;
  s record;
BEGIN
  -- schema 防错：扫描与读写都限定在 current_schema()，固定的三张表与两条序列必须在这个 schema 里。search_path 没有指向
  -- 导入的业务 schema（第一个存在的 schema 不是它）时报错退出，不按搜索路径去别的 schema 解析同名对象；下面的表与序列
  -- 一律带 schema 限定（临时 schema 里的同名表也不会遮住它们）
  IF schema_name IS NULL THEN
    RAISE EXCEPTION 'search_path 里没有存在的 schema，current_schema() 为空，没有改任何序列'
      USING HINT = '把 search_path 设为导入根 SQL 的业务 schema 再执行';
  END IF;
  SELECT string_agg(obj.name, '、' ORDER BY obj.ord) INTO absent
  FROM unnest(ARRAY['system_tenant', 'system_oauth2_access_token', 'system_oauth2_refresh_token',
                    'system_tenant_seq', 'system_oauth2_access_token_seq']) WITH ORDINALITY AS obj(name, ord)
  WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = schema_name AND c.relname = obj.name
                      AND CASE WHEN obj.name LIKE '%\_seq' THEN c.relkind = 'S' ELSE c.relkind IN ('r', 'p') END);
  IF absent IS NOT NULL THEN
    RAISE EXCEPTION 'current_schema()（%）里没有 %：search_path 没有指向导入的业务 schema，没有改任何序列', schema_name, absent
      USING HINT = '把 search_path 设为导入根 SQL 的业务 schema 再执行';
  END IF;

  -- 分区随根表读取。业务 schema 里的分区若属于外部根表，下面的扫描会漏掉它的租户编号。
  SELECT c.relname INTO t
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
  JOIN pg_catalog.pg_class root ON root.oid = pg_catalog.pg_partition_root(c.oid)
  JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
  WHERE n.nspname = schema_name AND c.relispartition AND root.relnamespace <> c.relnamespace
    AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
    AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype)
  ORDER BY c.relname LIMIT 1;
  IF FOUND THEN
    RAISE EXCEPTION '分区 %.% 的根表位于其它 schema，租户编号可能漏扫，未改序列', schema_name, t;
  END IF;

  -- 租户编号的候选：当前 schema 里带整数 tenant_id 列的普通表与分区表的父表（分区随父表一起读，经父表读取时分区自己的
  -- 策略不生效），列未删除、类型为 int8/int4/int2；另加 system_tenant.id
  SELECT COALESCE(array_agg(CAST(c.relname AS text) ORDER BY c.relname), '{}') INTO tenant_tables
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = schema_name AND c.relkind IN ('r', 'p') AND NOT c.relispartition
    AND EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a
                WHERE a.attrelid = c.oid AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped
                  AND a.atttypid IN ('int8'::regtype, 'int4'::regtype, 'int2'::regtype));

  -- 行级安全：对当前账号生效 RLS 的候选表，读到的最大编号可能偏小
  SELECT string_agg(CAST(c.relname AS text), '、' ORDER BY c.relname) INTO hidden
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = schema_name AND c.relkind IN ('r', 'p') AND NOT c.relispartition
    AND (CAST(c.relname AS text) = ANY (tenant_tables)
         OR c.relname IN ('system_tenant', 'system_oauth2_access_token', 'system_oauth2_refresh_token'))
    AND row_security_active(c.oid);
  IF hidden IS NOT NULL THEN
    RAISE EXCEPTION '当前账号读取 % 时受行级安全策略限制，看不到全部行，已用的最大编号可能被隐藏，没有改任何序列', hidden
      USING ERRCODE = 'insufficient_privilege',
            HINT = '用这些表的所有者（表未设 FORCE ROW LEVEL SECURITY）或有 BYPASSRLS 的部署账号执行；不要为此关闭表的 RLS';
  END IF;
  PERFORM set_config('row_security', 'off', true);

  -- 两条序列的权限：读 last_value 要 SELECT，setval 要 UPDATE；报错列表按固定顺序（租户序列在前）
  SELECT string_agg(seq.name, '、' ORDER BY seq.ord) INTO missing
  FROM unnest(ARRAY['system_tenant_seq', 'system_oauth2_access_token_seq']) WITH ORDINALITY AS seq(name, ord)
  WHERE NOT has_sequence_privilege(format('%I.%I', schema_name, seq.name), 'SELECT')
     OR NOT has_sequence_privilege(format('%I.%I', schema_name, seq.name), 'UPDATE');
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION '当前账号对序列 % 缺少 SELECT 或 UPDATE 权限（setval 要 UPDATE），没有改任何序列', missing
      USING ERRCODE = 'insufficient_privilege';
  END IF;

  -- 第一遍读完全部最大编号与序列状态后再推进；第二遍按同一候选重扫核对
  FOR pass IN 1..2 LOOP
    EXECUTE format('SELECT COALESCE(MAX(id), 0) FROM %I.system_tenant', schema_name) INTO tenant_used;
    FOREACH t IN ARRAY tenant_tables LOOP
      EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I.%I', schema_name, t) INTO m;
      tenant_used := GREATEST(tenant_used, m);
    END LOOP;
    -- 刷新令牌与访问令牌都从 system_oauth2_access_token_seq 取主键
    EXECUTE format('SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM %1$I.system_oauth2_access_token), '
                   '(SELECT COALESCE(MAX(id), 0) FROM %1$I.system_oauth2_refresh_token))', schema_name) INTO token_used;
    -- 下一次取号：is_called 为真时 last_value + 1，否则 last_value 本身
    EXECUTE format('SELECT last_value, is_called FROM %I.system_tenant_seq', schema_name) INTO s;
    tenant_next := CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END;
    EXECUTE format('SELECT last_value, is_called FROM %I.system_oauth2_access_token_seq', schema_name) INTO s;
    token_next := CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END;
    EXIT WHEN pass = 2;
    IF tenant_next <= tenant_used THEN
      PERFORM setval(format('%I.system_tenant_seq', schema_name), tenant_used);
    END IF;
    IF token_next <= token_used THEN
      PERFORM setval(format('%I.system_oauth2_access_token_seq', schema_name), token_used);
    END IF;
  END LOOP;

  RAISE NOTICE 'system_tenant_seq next=% used=%', tenant_next, tenant_used;
  RAISE NOTICE 'system_oauth2_access_token_seq next=% used=%', token_next, token_used;
  IF tenant_next <= tenant_used THEN
    RAISE EXCEPTION 'system_tenant_seq 的下一个值 % 不大于已用的租户编号 %', tenant_next, tenant_used;
  END IF;
  IF token_next <= token_used THEN
    RAISE EXCEPTION 'system_oauth2_access_token_seq 的下一个值 % 不大于已用的令牌编号 %', token_next, token_used;
  END IF;
END
$$;
