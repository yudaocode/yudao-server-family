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
-- 令牌表及全部带 tenant_id 的业务表，对两条序列有 SELECT 与 UPDATE 权限（服务运行用的最小权限账号只需 USAGE，
-- 不必用它执行本脚本）。读不到的表直接报错退出，不会跳过。
--
-- 执行：psql -X -v ON_ERROR_STOP=1 -d <库名> -f rust/deploy/postgresql-after-import.sql
-- （e2e/rust/run.sh 与 rust/server/tests/common 在导入后执行同一文件。）

-- 租户序列：推到 system_tenant 与当前 schema 普通表里整数 tenant_id 列已用的最大编号
DO $$
DECLARE
  t text;
  m bigint;
  used bigint;
  s record;
BEGIN
  SELECT COALESCE(MAX(id), 0) INTO used FROM system_tenant;
  FOR t IN SELECT DISTINCT CAST(c.table_name AS text) FROM information_schema.columns c
           JOIN information_schema.tables tb ON tb.table_schema = c.table_schema AND tb.table_name = c.table_name
           WHERE c.table_schema = current_schema() AND c.column_name = 'tenant_id' AND tb.table_type = 'BASE TABLE'
             AND c.data_type IN ('bigint', 'integer', 'smallint') LOOP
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

-- 令牌序列：刷新令牌与访问令牌都从 system_oauth2_access_token_seq 取主键（Java 9be291b8 两个 DO 的 @KeySequence）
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

-- 核对：两行的 next 都应大于 used。原样导入后执行前租户一行为 167|172，执行后为 173|172。
SELECT 'system_tenant_seq' AS sequence,
       CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END AS next,
       GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_tenant), (SELECT COALESCE(MAX(tenant_id), 0) FROM system_role)) AS used
FROM system_tenant_seq s
UNION ALL
SELECT 'system_oauth2_access_token_seq',
       CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END,
       GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token),
                (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token))
FROM system_oauth2_access_token_seq s;
