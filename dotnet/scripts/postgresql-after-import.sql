-- 导入根 sql/postgresql/ruoyi-vue-pro.sql 之后、首次经接口创建租户之前，由部署方显式执行一次（服务启动时只读检查，不执行本脚本）。
-- 原因（dotnet/AGENTS.md 第 13 节「PostgreSQL 主库的差异」）：原样脚本的 system_tenant_seq 从 167 开始，而种子 system_role 已有
-- tenant_id 为 167～172 的「租户管理员」角色（system_tenant 只到 166）；新租户取到这些编号时报 1_002_002_001，回滚后序列照样前移。
-- 做法：把租户序列推到 system_tenant 与所有带 tenant_id 列的表里已用的最大编号，只前移、可重复执行；根 SQL 保持原样。
-- OAuth2 令牌序列（同节）：Java 9be291b 的刷新令牌与访问令牌都取 system_oauth2_access_token_seq，.NET 修订前刷新令牌按表名取
-- system_oauth2_refresh_token_seq，写过刷新令牌的库里刷新令牌编号可能超过访问令牌序列；修订后两者共用访问令牌序列，未推进时签发与已有
-- 主键冲突（23505，登录整笔回滚）。把访问令牌序列推到两张令牌表已用的最大编号，只前移、可重复执行；原样导入或只由 Java 写过的库不变。
-- 升级到该修订时，修订前 .NET 写过令牌的库在停服或无签发时执行一次同一文件（已推进的租户序列不再改动）。之后要回切到修订前的
-- 版本，先停掉本版本再执行 postgresql-before-rollback.sql，把不再使用的 system_oauth2_refresh_token_seq 推过刷新令牌表的最大编号。
-- 执行前提（必须同时满足，否则「只前移」不成立）：导入或升级已提交；本服务所有实例（新旧版本）、其它部署实例（Java、其它语言实现）、
-- 迁移任务及任何会建租户、签发令牌、调用这两条序列或写带 tenant_id 表的程序都已停止、数据库连接已关闭，执行期间没有并发写入与取号
-- （序列定制为 CACHE 大于 1 时，旧会话手里预取的编号在 setval 之后仍会发出；根 SQL 的序列是默认的 CACHE 1）。
-- 脚本先读各表最大编号、再单独 setval，两步之间不加锁、不是原子的比较并更新，setval 立即生效且不随事务回滚；执行期间若有其它会话取号或写入，序列可能落后于新写入的编号或被推回。
-- 新开 psql -X 会话执行，search_path 的第一个可用 schema 必须是导入的业务 schema（脚本里的表与序列都是不带 schema 的名称，按它解析）。
-- 执行账号是部署（运维）角色，要有：
--   业务 schema 的 USAGE（表与序列的权限不含 schema 权限；缺少时这个 schema 被 search_path 跳过，current_schema() 变为后面第一个有
--   USAGE 的 schema，search_path 里还有 public 时就是 public，后面没有可用 schema 时才为空；后面的 schema 没有同名对象时报 relation
--   "system_tenant" does not exist 退出，有同名对象时改落到它们上、照常执行）；
--   system_tenant、两张令牌表与当前 schema 里全部带整数 tenant_id 的表的 SELECT；system_tenant_seq 与 system_oauth2_access_token_seq 的
--   SELECT（读 last_value、is_called），需要前移的序列还要 UPDATE（setval）；
--   这些表的全部行都可见：表开了行级安全时，部署角色要是没有 FORCE ROW LEVEL SECURITY 的表所有者、BYPASSRLS 角色或超级用户。根 SQL 没有开行级安全。
-- 服务运行用的业务账号只需要它本来就有的 schema USAGE、表的读写与序列的 USAGE（取号），不需要也不应为本脚本另授上面的权限。
-- 无法证明读到了全部行或无法改完时报错退出（psql ON_ERROR_STOP，退出码 3），两条序列都不改：
--   行级安全：候选表或 system_tenant、两张令牌表里有对执行账号生效的行级安全（row_security_active：开了 RLS 且账号不是表所有者、没有
--   BYPASSRLS、不是超级用户，或表设了 FORCE）时报错并列出表名。此时 MAX 只按策略放行的行计算，被隐藏的高位编号（如 9001）漏算，序列推不
--   到位，之后建租户撞上已用编号（5cf1aca 离线实跑：修订前部署账号有 SELECT、9001 被策略隐藏时退出 0，下一次取 173）。脚本不关闭、不绕过
--   行级安全，换表所有者、BYPASSRLS 角色或超级用户执行，或由表所有者调整策略。会话里 row_security 设为 off 时，受策略限制的查询本身报错。
--   权限：读不到的表或序列在取值时报 permission denied；需要前移的序列没有 UPDATE 时，在任何 setval 之前报错（修订前两条序列分两段处理，
--   令牌序列缺 UPDATE 时租户序列已前移）。
-- 两条序列在同一个 DO 块里：先查行级安全，读完全部最大编号与两条序列的状态，核对要前移的序列的 UPDATE 权限，都通过后才 setval。setval
-- 不随事务回滚，所以靠先查后改而不是事务；检查通过后第二条 setval 仍可能因语句被取消等失败，这时第一条已生效，重新执行即可（只前移）。
-- 候选表从 pg_catalog 枚举（pg_class、pg_attribute 对所有角色可见，不按表权限裁剪；information_schema 会隐去当前角色没有任何权限的表），
-- 所以执行账号对其中某张表没有 SELECT 时，读取它的最大编号报 permission denied，脚本随 ON_ERROR_STOP 退出、序列不改，不会静默跳过。
-- 扫描范围：候选表是 current_schema() 里的普通表、分区表与分区（relkind r、p，不含视图、物化视图、外部表）中，
-- 列名恰为 tenant_id、类型直接是 bigint、integer、smallint 且未删除的列（以这些类型为基础的域类型不算，这类表不参与）。读取不加 ONLY，
-- 候选表的继承子表与分区（包括建在其它 schema 里的）经父表一并计入；当前 schema 里的分区另按分区本身读取，所以父表建在其它 schema 时
-- 分区的编号同样计入（33144e8 PG 部署实证：修订前分区只经父表读取，父表在 other、分区在 public 时漏算，只推进到 172）。直接读取的表
-- 各自检查权限与行级安全。不是候选表子表的、其它 schema（包括 search_path 里的其它 schema）里的表不扫描。同名列不是整数的表不参与比较
-- （自定义表的同名列若不是租户编号，只要是整数仍会参与，按需排除）。
-- 业务 schema 核对：system_tenant、两张令牌表与两条序列必须都在 current_schema() 里，否则报错退出、两条序列都不改（search_path 把别的
-- schema 排在业务 schema 前面时，不带 schema 的名称会解析到后面的业务表，而候选表只在 current_schema() 里扫描，修订前照常退出 0、漏算后
-- 不推进；同 Go deploy/postgresql-after-import.sql 的预检）。
-- 末尾的核对段按同一候选重扫（同样先查行级安全），以 NOTICE 输出两条序列的下一次取号、已用的最大编号及所在的表（含自定义表），序列仍落后
-- 时报错；最后一行是 last_value|is_called|租户最大编号|角色所属租户最大编号（scripts/testdb.sh 按它核对）。
-- 执行：psql -X -At -v ON_ERROR_STOP=1 -d <库名> -f dotnet/scripts/postgresql-after-import.sql（scripts/testdb.sh 导入后执行同一文件）。
DO $$
DECLARE
  t text;
  m bigint;
  hidden text;
  tenant_used bigint;
  token_used bigint;
  tenant_state record;
  token_state record;
  tenant_behind boolean;
  token_behind boolean;
BEGIN
  -- 0. 固定的表与序列必须在 current_schema() 里（不带 schema 的名称与候选表扫描落在同一个 schema）
  SELECT string_agg(name, ', ' ORDER BY name) INTO hidden FROM unnest(ARRAY['system_tenant', 'system_oauth2_access_token',
      'system_oauth2_refresh_token', 'system_tenant_seq', 'system_oauth2_access_token_seq']) AS name
   WHERE to_regclass(format('%I.%I', current_schema(), name)) IS NULL;
  IF current_schema() IS NULL OR hidden IS NOT NULL THEN
    RAISE EXCEPTION '当前 schema（%）里没有 %，search_path 的第一个可用 schema 不是导入的业务 schema，两条序列都未改', current_schema(),
      COALESCE(hidden, '任何业务表') USING HINT = '执行前 SET search_path 让业务 schema 排第一，并确认执行账号有它的 USAGE';
  END IF;

  -- 1. 行级安全对执行账号生效时 MAX 读不全，任何读取与 setval 之前报错
  SELECT string_agg(name, ', ' ORDER BY name) INTO hidden FROM (
    SELECT CAST(c.relname AS text) AS name FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
      JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
     WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND a.attname = 'tenant_id' AND a.attnum > 0
       AND NOT a.attisdropped AND a.atttypid IN ('bigint'::regtype, 'integer'::regtype, 'smallint'::regtype)
       AND row_security_active(c.oid)
    UNION
    SELECT name FROM unnest(ARRAY['system_tenant', 'system_oauth2_access_token', 'system_oauth2_refresh_token']) AS name
     WHERE row_security_active(name)
  ) h;
  IF hidden IS NOT NULL THEN
    RAISE EXCEPTION '当前账号 % 在这些表上受行级安全限制，读到的最大编号可能偏小，两条序列都未改：%', current_user, hidden
      USING HINT = '用表所有者（表未设 FORCE ROW LEVEL SECURITY）、BYPASSRLS 角色或超级用户执行，不要关闭行级安全';
  END IF;

  -- 2. 已用编号与两条序列的状态（读不到的表或序列在这里报 permission denied）
  SELECT COALESCE(MAX(id), 0) INTO tenant_used FROM system_tenant;
  FOR t IN SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND a.attname = 'tenant_id' AND a.attnum > 0
             AND NOT a.attisdropped AND a.atttypid IN ('bigint'::regtype, 'integer'::regtype, 'smallint'::regtype)
           ORDER BY c.relname LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I', t) INTO m;
    tenant_used := GREATEST(tenant_used, m);
  END LOOP;
  token_used := GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token),
                         (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token));
  SELECT last_value, is_called INTO tenant_state FROM system_tenant_seq;
  SELECT last_value, is_called INTO token_state FROM system_oauth2_access_token_seq;
  -- 下一次取号（is_called 为 t 时 last_value + 1，否则 last_value）不大于已用的最大编号时才推进
  tenant_behind := tenant_state.last_value < tenant_used OR (tenant_state.last_value = tenant_used AND NOT tenant_state.is_called);
  token_behind := token_state.last_value < token_used OR (token_state.last_value = token_used AND NOT token_state.is_called);

  -- 3. 要前移的序列先核对 UPDATE 权限，在任何 setval 之前失败
  IF tenant_behind AND NOT has_sequence_privilege('system_tenant_seq', 'UPDATE') THEN
    RAISE EXCEPTION 'system_tenant_seq 需要前移到 %，当前账号 % 没有该序列的 UPDATE 权限，两条序列都未改', tenant_used, current_user;
  END IF;
  IF token_behind AND NOT has_sequence_privilege('system_oauth2_access_token_seq', 'UPDATE') THEN
    RAISE EXCEPTION 'system_oauth2_access_token_seq 需要前移到 %，当前账号 % 没有该序列的 UPDATE 权限，两条序列都未改', token_used, current_user;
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
-- 核对段：按同一候选重扫，序列的下一次取号不大于已用的最大编号时报错；NOTICE 给出最大编号所在的表（含自定义表）。
DO $$
DECLARE
  t text;
  m bigint;
  hidden text;
  used bigint;
  used_by text := 'system_tenant';
  next_value bigint;
  s record;
BEGIN
  SELECT string_agg(name, ', ' ORDER BY name) INTO hidden FROM (
    SELECT CAST(c.relname AS text) AS name FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
      JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
     WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND a.attname = 'tenant_id' AND a.attnum > 0
       AND NOT a.attisdropped AND a.atttypid IN ('bigint'::regtype, 'integer'::regtype, 'smallint'::regtype)
       AND row_security_active(c.oid)
    UNION
    SELECT name FROM unnest(ARRAY['system_tenant', 'system_oauth2_access_token', 'system_oauth2_refresh_token']) AS name
     WHERE row_security_active(name)
  ) h;
  IF hidden IS NOT NULL THEN
    RAISE EXCEPTION '当前账号 % 在这些表上受行级安全限制，无法核对已用编号：%', current_user, hidden
      USING HINT = '用表所有者（表未设 FORCE ROW LEVEL SECURITY）、BYPASSRLS 角色或超级用户执行，不要关闭行级安全';
  END IF;

  SELECT COALESCE(MAX(id), 0) INTO used FROM system_tenant;
  FOR t IN SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND a.attname = 'tenant_id' AND a.attnum > 0
             AND NOT a.attisdropped AND a.atttypid IN ('bigint'::regtype, 'integer'::regtype, 'smallint'::regtype)
           ORDER BY c.relname LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I', t) INTO m;
    IF m > used THEN
      used := m;
      used_by := t;
    END IF;
  END LOOP;
  SELECT last_value, is_called INTO s FROM system_tenant_seq;
  next_value := CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END;
  RAISE NOTICE 'system_tenant_seq 下一次取号 %，已用的最大租户编号 %（%）', next_value, used, used_by;
  IF next_value <= used THEN
    RAISE EXCEPTION 'system_tenant_seq 的下一次取号 % 不大于已用的租户编号 %（%）', next_value, used, used_by;
  END IF;

  used := GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token),
                   (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token));
  SELECT last_value, is_called INTO s FROM system_oauth2_access_token_seq;
  next_value := CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END;
  RAISE NOTICE 'system_oauth2_access_token_seq 下一次取号 %，两张令牌表已用的最大编号 %', next_value, used;
  IF next_value <= used THEN
    RAISE EXCEPTION 'system_oauth2_access_token_seq 的下一次取号 % 不大于已用的令牌编号 %', next_value, used;
  END IF;
END
$$;
-- 核对行：is_called 为 t 且 last_value 不小于后两列时，下一次取号大于租户与角色两张表已用的租户编号（全部候选表由上一段核对）。
-- 原样导入未执行前为 167|f|166|172（下一次取号 167，与种子角色冲突）；执行后为 172|t|166|172（下一次 173）。
SELECT s.last_value, s.is_called, (SELECT MAX(id) FROM system_tenant) AS tenant_max, (SELECT MAX(tenant_id) FROM system_role) AS role_tenant_max
FROM system_tenant_seq s;
