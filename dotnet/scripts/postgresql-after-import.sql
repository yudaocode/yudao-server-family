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
-- 用部署的业务 schema 作为 current_schema（search_path 指向导入的 schema），以能读取 system_tenant、两张令牌表及全部带 tenant_id
-- 的业务表、能对两条序列执行 setval 的部署账号执行；读不到的表会让脚本报错退出（ON_ERROR_STOP），不会跳过。
-- 只扫描当前 schema 的普通表（BASE TABLE，不含视图）里整数类型（bigint、integer、smallint）的 tenant_id 列；自定义表的同名列若不是租户
-- 编号或不是整数，不参与比较。末尾的核对只列租户与角色两张表，部署到含自定义表的 schema 时按需另行核对。
-- 执行：psql -X -At -v ON_ERROR_STOP=1 -d <库名> -f dotnet/scripts/postgresql-after-import.sql（scripts/testdb.sh 导入后执行同一文件）。
DO $$
DECLARE
  t text;
  m bigint;
  used bigint;
BEGIN
  SELECT COALESCE(MAX(id), 0) INTO used FROM system_tenant;
  FOR t IN SELECT DISTINCT CAST(c.table_name AS text) FROM information_schema.columns c
           JOIN information_schema.tables tb ON tb.table_schema = c.table_schema AND tb.table_name = c.table_name
           WHERE c.table_schema = current_schema() AND c.column_name = 'tenant_id' AND tb.table_type = 'BASE TABLE'
             AND c.data_type IN ('bigint', 'integer', 'smallint') LOOP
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
