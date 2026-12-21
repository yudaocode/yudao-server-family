#!/usr/bin/env bash
# 从 rust/ 运行 bash system/tests/fixtures/sqlserver/run.sh，仅验证驱动与 SQL 方言。
set -euo pipefail
cd "$(dirname "$0")"
schema=../../../../../sql/sqlserver/ruoyi-vue-pro.sql
test -r "$schema"
cargo test --locked --no-run

export MSSQL_SA_PASSWORD="Yd1!$(openssl rand -hex 16)"
id=$(docker run --rm -d --platform linux/amd64 --memory 2560m \
    -e ACCEPT_EULA=Y -e MSSQL_PID=Developer -e MSSQL_SA_PASSWORD \
    -p 127.0.0.1::1433 mcr.microsoft.com/mssql/server:2019-latest)
trap 'docker rm -f "$id" >/dev/null' EXIT
sqlcmd() {
    docker exec -i "$id" sh -c '
        export SQLCMDPASSWORD="$MSSQL_SA_PASSWORD"
        exec /opt/mssql-tools18/bin/sqlcmd -C -S localhost -U sa -b -r1 "$@"
    ' sh "$@"
}
for attempt in {1..90}; do
    if sqlcmd -l 2 -Q 'SELECT 1' >/dev/null 2>&1; then
        break
    fi
    sleep 1
done
sqlcmd -Q 'SELECT @@VERSION'
sqlcmd -Q 'CREATE DATABASE rust_probe'
sqlcmd -d rust_probe -f 65001 < "$schema" >/dev/null
port=$(docker port "$id" 1433/tcp)
YUDAO_TEST_SQLSERVER_PORT="${port##*:}" cargo test --locked -- --ignored --nocapture
