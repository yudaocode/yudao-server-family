-- 导入根 sql/postgresql/ruoyi-vue-pro.sql 之后、首次经接口创建租户之前，由部署方显式执行一次（服务启动时只读检查，不执行本脚本）。
-- 原因（dotnet/AGENTS.md 第 13 节「PostgreSQL 主库的差异」）：原样脚本的 system_tenant_seq 从 167 开始，而种子 system_role 已有
-- tenant_id 为 167～172 的「租户管理员」角色（system_tenant 只到 166）；新租户取到这些编号时报 1_002_002_001，回滚后序列照样前移。
-- 做法：把序列推到 system_tenant 与所有带 tenant_id 列的表里已用的最大编号，只前移、可重复执行；根 SQL 保持原样。
-- 执行：psql -X -At -v ON_ERROR_STOP=1 -d <库名> -f dotnet/scripts/postgresql-after-import.sql（scripts/testdb.sh 导入后执行同一文件）。
DO $$
DECLARE
  t text;
  m bigint;
  used bigint;
BEGIN
  SELECT COALESCE(MAX(id), 0) INTO used FROM system_tenant;
  FOR t IN SELECT DISTINCT CAST(table_name AS text) FROM information_schema.columns
           WHERE table_schema = current_schema() AND column_name = 'tenant_id' LOOP
    EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I', t) INTO m;
    used := GREATEST(used, m);
  END LOOP;
  IF (SELECT last_value FROM system_tenant_seq) <= used THEN
    PERFORM setval('system_tenant_seq', used);
  END IF;
END
$$;
-- 核对：is_called 为 t 且 last_value 不小于后两列时，下一次取号大于所有已用的租户编号。
-- 原样导入未执行上面一段时为 167|f|166|172（下一次取号 167，与种子角色冲突）；执行后为 172|t|166|172（下一次 173）。
SELECT s.last_value, s.is_called, (SELECT MAX(id) FROM system_tenant) AS tenant_max, (SELECT MAX(tenant_id) FROM system_role) AS role_tenant_max
FROM system_tenant_seq s;
