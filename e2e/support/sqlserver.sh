# SQL Server。镜像不支持初始化脚本，启动后建库、建账号，再用仓库原始脚本导入。
SQLCMD='SQLCMD=/opt/mssql-tools18/bin/sqlcmd; args=(-C); [[ -x $SQLCMD ]] || { SQLCMD=/opt/mssql-tools/bin/sqlcmd; args=(); }
exec "$SQLCMD" "${args[@]}" -S 127.0.0.1 -b -r1'

# 用法：sqlserver_cmd <账号> <口令> [sqlcmd 参数…]。语句从标准输入读取，口令经环境变量传递。
sqlserver_cmd() {
  local user="$1" SQLCMDPASSWORD="$2"
  shift 2
  export SQLCMDPASSWORD
  docker_cmd exec -i -e SQLCMDPASSWORD "$CONTAINER_ID" bash -c "$SQLCMD -U \"\$@\"" sqlcmd "$user" "$@"
}

start_sqlserver() {
  local MSSQL_SA_PASSWORD="$(pg_test_password)" deadline
  export MSSQL_SA_PASSWORD
  CONTAINER_ID="$(docker_cmd run -d --platform linux/amd64 --memory=2g --name "$CONTAINER_NAME" --label "$RUN_LABEL" \
    -e ACCEPT_EULA=Y -e MSSQL_PID=Developer -e MSSQL_MEMORY_LIMIT_MB=1536 -e MSSQL_SA_PASSWORD \
    -p 127.0.0.1::1433 "$DB_IMAGE")"
  DB_PORT="$(docker_cmd port "$CONTAINER_ID" 1433/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  deadline=$((SECONDS + DB_TIMEOUT_SECONDS))
  until sqlserver_cmd sa "$MSSQL_SA_PASSWORD" <<<'SELECT 1' >/dev/null 2>&1; do
    [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$CONTAINER_ID")" == true ]] || fail "SQL Server 容器已退出"
    (( SECONDS < deadline )) || fail "SQL Server 启动超时"
    sleep 1
  done
  # 用例要查询持锁会话并终止它，另给这两项服务器权限
  sqlserver_cmd sa "$MSSQL_SA_PASSWORD" >"$RUN_DIR/import.log" 2>&1 <<SQL || fail "SQL Server 建库失败，见 $RUN_DIR/import.log"
CREATE DATABASE [$DB_NAME];
GO
-- MySQL/InnoDB reads use a snapshot while another transaction holds a row lock.
-- Enable the equivalent SQL Server isolation for service-level concurrency probes.
ALTER DATABASE [$DB_NAME] SET READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE;
GO
CREATE LOGIN [$DB_USER] WITH PASSWORD = '$DB_PASSWORD', DEFAULT_DATABASE = [$DB_NAME];
GRANT VIEW SERVER STATE TO [$DB_USER];
GRANT ALTER ANY CONNECTION TO [$DB_USER];
GO
USE [$DB_NAME];
CREATE USER [$DB_USER] FOR LOGIN [$DB_USER];
ALTER ROLE db_owner ADD MEMBER [$DB_USER];
GO
SQL
  sqlserver_cmd "$DB_USER" "$DB_PASSWORD" -d "$DB_NAME" -I <"$INIT_SQL" >>"$RUN_DIR/import.log" 2>&1 \
    || fail "SQL Server 导入失败，见 $RUN_DIR/import.log"
}

# 输出与 mysql -N 相同：制表符分隔、不带表头。
sqlserver_query() {
  sqlserver_cmd "$DB_USER" "$DB_PASSWORD" -d "$DB_NAME" -I -h -1 -W -s $'\t' <<<"SET NOCOUNT ON; $1"
}
