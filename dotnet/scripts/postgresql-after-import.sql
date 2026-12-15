-- 导入根 sql/postgresql/ruoyi-vue-pro.sql 之后、首次经接口创建租户之前，由部署方显式执行一次（服务启动时只读检查，不执行本脚本）。
-- 原因（dotnet/AGENTS.md 第 13 节「PostgreSQL 主库的差异」）：原样脚本的 system_tenant_seq 从 167 开始，而种子 system_role 已有
-- tenant_id 为 167～172 的「租户管理员」角色（system_tenant 只到 166）；新租户取到这些编号时报 1_002_002_001，回滚后序列照样前移。
-- 做法：把序列推到 system_tenant 与所有带 tenant_id 列的表里已用的最大编号，只前移、可重复执行；根 SQL 保持原样。
-- 第二段（OAuth2 令牌序列，同节）：Java 9be291b 的刷新令牌与访问令牌都取 system_oauth2_access_token_seq，.NET 修订前刷新令牌按表名取
-- system_oauth2_refresh_token_seq，写过刷新令牌的库里刷新令牌编号可能超过访问令牌序列；修订后两者共用访问令牌序列，未推进时签发与已有
-- 主键冲突（23505，登录整笔回滚）。把访问令牌序列推到两张令牌表已用的最大编号，只前移、可重复执行；原样导入或只由 Java 写过的库不变。
-- 升级到该修订时，修订前 .NET 写过令牌的库在停服或无签发时执行一次同一文件（第一段对已推进的租户序列不再改动）。之后要回切到修订前的
-- 版本，先停掉本版本再执行 postgresql-before-rollback.sql，把不再使用的 system_oauth2_refresh_token_seq 推过刷新令牌表的最大编号。
-- 执行前提（必须同时满足，否则「只前移」不成立）：导入或升级已提交；本服务所有实例（新旧版本）、其它部署实例（Java、其它语言实现）、
-- 迁移任务及任何会建租户、签发令牌、调用这两条序列或写带 tenant_id 表的程序都已停止、数据库连接已关闭，执行期间没有并发写入与取号
-- （序列定制为 CACHE 大于 1 时，旧会话手里预取的编号在 setval 之后仍会发出；根 SQL 的序列是默认的 CACHE 1）。
-- 脚本先读各表最大编号、再单独 setval，两步之间不加锁、不是原子的比较并更新，setval 立即生效且不随事务回滚；执行期间若有其它会话取号或写入，序列可能落后于新写入的编号或被推回。
-- 两段 DO 各自执行：第二段失败（如缺令牌表或令牌序列的权限）时，第一段已做的 setval 不会撤销；补齐权限后复跑，两段都按各自的只前移条件收敛。
-- 新开 psql -X 会话执行，search_path 的第一个可用 schema 必须是导入的业务 schema（脚本里的表与序列都是不带 schema 的名称，按它解析）。
-- 执行账号是部署（运维）角色，要有：
--   业务 schema 的 USAGE（表与序列的权限不含 schema 权限；缺少时这个 schema 被 search_path 跳过，current_schema() 变为后面第一个有
--   USAGE 的 schema，search_path 里还有 public 时就是 public，后面没有可用 schema 时才为空；后面的 schema 没有同名对象时报 relation
--   "system_tenant" does not exist 退出，有同名对象时改落到它们上、照常执行）；
--   system_tenant、两张令牌表与当前 schema 里全部带整数 tenant_id 的表的 SELECT；system_tenant_seq 与 system_oauth2_access_token_seq 的
--   SELECT（读 last_value、is_called）与 UPDATE（setval）；
--   这些表的全部行都可见：表开了行级安全时，部署角色要是没有 FORCE ROW LEVEL SECURITY 的表所有者、BYPASSRLS 角色或超级用户，否则
--   MAX(tenant_id) 只按策略放行的行计算，脚本照常退出、序列可能停在看不见的行之下。根 SQL 没有开行级安全。
-- 服务运行用的业务账号只需要它本来就有的 schema USAGE、表的读写与序列的 USAGE（取号），不需要也不应为本脚本另授上面的权限。
-- 候选表从 pg_catalog 枚举（pg_class、pg_attribute 对所有角色可见，不按表权限裁剪；information_schema 会隐去当前角色没有任何权限的表），
-- 所以执行账号对其中某张表没有 SELECT 时，读取它的最大编号报 permission denied，脚本随 ON_ERROR_STOP 退出、序列不改，不会静默跳过。
-- 扫描范围：候选表是 current_schema() 里的普通表与分区表（relkind r、p，不含视图、物化视图、外部表）中，列名恰为 tenant_id、类型直接是
-- bigint、integer、smallint 且未删除的列（以这些类型为基础的域类型不算，这类表不参与）。读取不加 ONLY，候选表的继承子表与分区（包括建在
-- 其它 schema 里的）经父表一并计入，只检查父表的权限；不是候选表子表的、其它 schema（包括 search_path 里的其它 schema）里的表不扫描。
-- 同名列不是整数的表不参与比较（自定义表的同名列若不是租户编号，只要是整数仍会参与，按需排除）。末尾的核对行只列租户与角色两张表，
-- 自定义表是否被推过要另行查询。
-- 执行：psql -X -At -v ON_ERROR_STOP=1 -d <库名> -f dotnet/scripts/postgresql-after-import.sql（scripts/testdb.sh 导入后执行同一文件）。
DO $$
DECLARE
  t text;
  m bigint;
  used bigint;
BEGIN
  SELECT COALESCE(MAX(id), 0) INTO used FROM system_tenant;
  FOR t IN SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c
           JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND a.attname = 'tenant_id' AND a.attnum > 0
             AND NOT a.attisdropped AND a.atttypid IN ('bigint'::regtype, 'integer'::regtype, 'smallint'::regtype)
           ORDER BY c.relname LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I', t) INTO m;
    used := GREATEST(used, m);
  END LOOP;
  IF (SELECT last_value FROM system_tenant_seq) <= used THEN
    PERFORM setval('system_tenant_seq', used);
  END IF;
END
$$;
DO $$
DECLARE
  used bigint;
  s record;
BEGIN
  used := GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token),
                   (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token));
  SELECT last_value, is_called INTO s FROM system_oauth2_access_token_seq;
  -- 下一次取号（is_called 为 t 时 last_value + 1，否则 last_value）不大于已用的最大编号时才推进
  IF s.last_value < used OR (s.last_value = used AND NOT s.is_called) THEN
    PERFORM setval('system_oauth2_access_token_seq', used);
  END IF;
END
$$;
-- 核对：is_called 为 t 且 last_value 不小于后两列时，下一次取号大于所有已用的租户编号。
-- 原样导入未执行第一段时为 167|f|166|172（下一次取号 167，与种子角色冲突）；执行后为 172|t|166|172（下一次 173）。
SELECT s.last_value, s.is_called, (SELECT MAX(id) FROM system_tenant) AS tenant_max, (SELECT MAX(tenant_id) FROM system_role) AS role_tenant_max
FROM system_tenant_seq s;
