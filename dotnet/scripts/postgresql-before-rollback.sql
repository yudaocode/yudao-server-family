-- PostgreSQL 主库从本版本回切到 a3b786d 之前的 .NET 版本（刷新令牌按表名取 system_oauth2_refresh_token_seq）之前，由部署方显式执行一次。
-- 原因（dotnet/AGENTS.md 第 13 节「PostgreSQL 主库的差异」）：本版本照 Java 9be291b 的 @KeySequence 让刷新令牌与访问令牌共用
-- system_oauth2_access_token_seq，system_oauth2_refresh_token_seq 不再前移；回切后的旧版本重新从它取刷新令牌编号，会与本版本写入的
-- 刷新令牌主键冲突（23505，登录整笔回滚）。访问令牌序列两代都用，不用改。
-- 做法：把 system_oauth2_refresh_token_seq 推到刷新令牌表已用的最大编号，只前移、可重复执行；从未写过刷新令牌的库不变。
-- 执行前提：本版本与其它会签发或刷新令牌的进程（含 Java 与其它语言实现）全部停止、连接已关闭，执行期间没有并发取号与写入；脚本先读最大编号
-- 再单独 setval，不是原子操作，setval 立即生效且不随事务回滚。新开 psql -X 会话，以导入的业务 schema 为 search_path 的第一个可用 schema
-- （脚本用不带 schema 的名称），用部署（运维）角色执行，它需要：业务 schema 的 USAGE（缺少时这个 schema 被 search_path
-- 跳过，current_schema() 变为后面第一个有 USAGE 的 schema、都没有时为空；后面没有同名对象时报 relation "system_oauth2_refresh_token"
-- does not exist 退出，有同名对象时改落到它们上）；system_oauth2_refresh_token 的 SELECT（读最大编号，该表开了行级安全时还要能看到全部行，
-- 同 postgresql-after-import.sql）；system_oauth2_refresh_token_seq 的 SELECT（脚本直接查询序列关系读 last_value、is_called，只有 UPDATE 时
-- 这一步报 permission denied 并整体退出）与 UPDATE（setval）。服务运行用的业务账号取号只需要它本来就有的 schema USAGE 与序列的 USAGE
-- （nextval），它读不了序列关系、也不能 setval，不要为本脚本给业务账号加这些权限。
-- 执行：psql -X -At -v ON_ERROR_STOP=1 -d <库名> -f dotnet/scripts/postgresql-before-rollback.sql，随后再启动旧版本。
DO $$
DECLARE
  used bigint;
  s record;
BEGIN
  SELECT COALESCE(MAX(id), 0) INTO used FROM system_oauth2_refresh_token;
  SELECT last_value, is_called INTO s FROM system_oauth2_refresh_token_seq;
  -- 下一次取号（is_called 为 t 时 last_value + 1，否则 last_value）不大于已用的最大编号时才推进
  IF s.last_value < used OR (s.last_value = used AND NOT s.is_called) THEN
    PERFORM setval('system_oauth2_refresh_token_seq', used);
  END IF;
END
$$;
-- 核对：last_value|is_called|刷新令牌最大编号；下一次取号大于第三列（表空时第三列为空）。
SELECT s.last_value, s.is_called, (SELECT MAX(id) FROM system_oauth2_refresh_token) AS refresh_max
FROM system_oauth2_refresh_token_seq s;
