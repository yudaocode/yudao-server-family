-- 回退到 456d65b 之前的 Rust 版本（刷新令牌按表名取 system_oauth2_refresh_token_seq）前，由部署方执行一次（rust/AGENTS.md 第 8 节）。
-- 现版与 Java 一样给刷新令牌取 system_oauth2_access_token_seq，system_oauth2_refresh_token_seq 停止前进；回退后的旧版本从它取号，
-- 会撞上现版写入的刷新令牌。本脚本把它推到刷新令牌表已用的最大编号，只前移、不回退当前值、不改数据，可重复执行。
-- 回退后再升级回现版时，按 postgresql-after-import.sql 对齐共用序列。
--
-- 执行前提同 postgresql-after-import.sql：先停掉现版的全部实例及其它会签发令牌的程序并断开连接，执行期间没有并发取号与写入，
-- 执行后再启动旧版本。账号需要读刷新令牌表，对该序列有 SELECT 与 UPDATE 权限。
--
-- 执行：psql -X -v ON_ERROR_STOP=1 -d <库名> -f rust/deploy/postgresql-before-rollback.sql
DO $$
DECLARE
  used bigint;
  s record;
BEGIN
  SELECT COALESCE(MAX(id), 0) INTO used FROM system_oauth2_refresh_token;
  SELECT last_value, is_called INTO s FROM system_oauth2_refresh_token_seq;
  -- 下一次取号：is_called 为真时 last_value + 1，否则 last_value 本身；不大于已用的编号时才推进
  IF s.last_value < used OR (s.last_value = used AND NOT s.is_called) THEN
    PERFORM setval('system_oauth2_refresh_token_seq', used);
  END IF;
END
$$;

-- 核对：next 应大于 used。
SELECT CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END AS next,
       (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token) AS used
FROM system_oauth2_refresh_token_seq s;
