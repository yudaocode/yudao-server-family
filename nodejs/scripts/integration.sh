#!/usr/bin/env bash
# Node.js 真库集成测试：新建本轮专用的数据库（MySQL，或 --db 指定的 PostgreSQL、SQL Server）与 Redis 容器（随机端口、随机库名
# 与凭据），用仓库根 sql/<库>/ruoyi-vue-pro.sql 初始化（SQL Server 镜像没有初始化目录，就绪后经 sqlcmd 导入；另建一个同一用户可访问的
# 空库 <库名>_peer；PostgreSQL、SQL Server 导入后执行 scripts/<库>-after-import.sql，同 e2e/nodejs/run.sh），运行
# test/integration/*.it.ts，结束后删除容器。
# 用法：pnpm test:integration [-- [--db mysql|postgresql|sqlserver] vitest 参数]；环境变量 DOCKER_CONTEXT_NAME（默认 desktop-linux）、
# MYSQL_IMAGE（默认 mysql:8.4）、POSTGRES_IMAGE（默认 postgres:17-alpine）、
# SQLSERVER_IMAGE（默认 mcr.microsoft.com/mssql/server:2019-latest，只有 amd64）、REDIS_IMAGE（默认 redis:7-alpine）。
set -euo pipefail

DB_KIND=mysql
# pnpm test:integration -- … 时去掉开头的 --
if [[ "${1:-}" == "--" ]]; then
  shift
fi
if [[ "${1:-}" == "--db" ]]; then
  DB_KIND="${2:?--db 需要参数 mysql、postgresql 或 sqlserver}"
  shift 2
fi
[[ "$DB_KIND" =~ ^(mysql|postgresql|sqlserver)$ ]] || { printf '[nodejs-it] 失败：--db 只接受 mysql、postgresql、sqlserver\n' >&2; exit 2; }

NODE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd -- "$NODE_DIR/.." && pwd)"
CONTEXT="${DOCKER_CONTEXT_NAME:-desktop-linux}"
MYSQL_IMAGE="${MYSQL_IMAGE:-mysql:8.4}"
POSTGRES_IMAGE="${POSTGRES_IMAGE:-postgres:17-alpine}"
SQLSERVER_IMAGE="${SQLSERVER_IMAGE:-mcr.microsoft.com/mssql/server:2019-latest}"
REDIS_IMAGE="${REDIS_IMAGE:-redis:7-alpine}"
INIT_SQL="$REPO_ROOT/sql/$DB_KIND/ruoyi-vue-pro.sql"

log() { printf '[nodejs-it] %s\n' "$*" >&2; }
fail() { log "失败：$*"; exit 1; }
docker_cmd() {
  env -u DOCKER_HOST -u DOCKER_CONTEXT -u DOCKER_TLS_VERIFY -u DOCKER_CERT_PATH docker --context "$CONTEXT" "$@"
}
rand_hex() { node -e 'process.stdout.write(require("node:crypto").randomBytes(Number(process.argv[1])).toString("hex"))' "$1"; }

[[ -f "$INIT_SQL" ]] || fail "找不到初始化脚本 $INIT_SQL"
docker_cmd version --format '{{.Server.Version}}' >/dev/null 2>&1 || fail "Docker context $CONTEXT 不可用"

RUN_HEX="$(rand_hex 4)"
RUN_DIR="$(mktemp -d)"
chmod 700 "$RUN_DIR"
LABEL="yudao-server-family.it-run=nodejs-$RUN_HEX"
DB_CONTAINER="yudao-family-it-nodejs-$RUN_HEX"
REDIS_CONTAINER="yudao-family-it-nodejs-redis-$RUN_HEX"
DB_NAME="yudao_it_$(rand_hex 4)"
PEER_DB_NAME="${DB_NAME}_peer"
DB_USER="it_$(rand_hex 4)"
DB_PASSWORD="$(rand_hex 16)"
REDIS_PASSWORD="$(rand_hex 16)"
SA_PASSWORD=""
if [[ "$DB_KIND" == sqlserver ]]; then
  # SQL Server 的密码策略要求大小写字母、数字与符号
  DB_PASSWORD="Yd1!$DB_PASSWORD"
  SA_PASSWORD="Yd1!$(rand_hex 16)"
fi

SUCCEEDED=0
DB_QUERY=""

cleanup() {
  local status=$?
  trap - EXIT INT TERM
  # 中途出错（如 set -u）时 $? 不一定非零，没走到最后一律按失败退出
  if [[ $SUCCEEDED -ne 1 && $status -eq 0 ]]; then
    status=1
  fi
  local name
  for name in "$DB_CONTAINER" "$REDIS_CONTAINER"; do
    local id
    id="$(docker_cmd ps -aq --filter "name=^/${name}$" --filter "label=$LABEL" 2>/dev/null || true)"
    if [[ -n "$id" ]]; then
      docker_cmd rm -f -v "$id" >/dev/null && log "已删除容器 $name" || log "警告：删除容器 $name 失败，请手动处理"
    fi
  done
  rm -rf "$RUN_DIR"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

(
  umask 077
  if [[ "$DB_KIND" == postgresql ]]; then
    printf 'POSTGRES_DB=%s\nPOSTGRES_USER=%s\nPOSTGRES_PASSWORD=%s\n' "$DB_NAME" "$DB_USER" "$DB_PASSWORD" >"$RUN_DIR/db.env"
  elif [[ "$DB_KIND" == sqlserver ]]; then
    printf 'ACCEPT_EULA=Y\nMSSQL_PID=Developer\nMSSQL_SA_PASSWORD=%s\n' "$SA_PASSWORD" >"$RUN_DIR/db.env"
  else
    printf 'MYSQL_ROOT_PASSWORD=%s\nMYSQL_DATABASE=%s\nMYSQL_USER=%s\nMYSQL_PASSWORD=%s\n' \
      "$(rand_hex 16)" "$DB_NAME" "$DB_USER" "$DB_PASSWORD" >"$RUN_DIR/db.env"
  fi
)
(
  umask 022
  printf 'requirepass %s\nsave ""\nappendonly no\n' "$REDIS_PASSWORD" >"$RUN_DIR/redis.conf"
  # 同一服务器上的另一个应用库（空库，同一用户可访问）：核对命名锁按库隔离
  if [[ "$DB_KIND" == postgresql ]]; then
    printf 'CREATE DATABASE "%s" OWNER "%s";\n' "$PEER_DB_NAME" "$DB_USER" >"$RUN_DIR/zz-peer.sql"
  elif [[ "$DB_KIND" == mysql ]]; then
    printf 'CREATE DATABASE `%s`;\nGRANT ALL PRIVILEGES ON `%s`.* TO `%s`@`%%`;\n' "$PEER_DB_NAME" "$PEER_DB_NAME" "$DB_USER" >"$RUN_DIR/zz-peer.sql"
  fi
)
chmod 755 "$RUN_DIR"

if [[ "$DB_KIND" == postgresql ]]; then
  DB_INTERNAL_PORT=5432
  docker_cmd run -d --name "$DB_CONTAINER" --label "$LABEL" --env-file "$RUN_DIR/db.env" -p 127.0.0.1::5432 \
    -v "$INIT_SQL:/docker-entrypoint-initdb.d/ruoyi-vue-pro.sql:ro" -v "$RUN_DIR/zz-peer.sql:/docker-entrypoint-initdb.d/zz-peer.sql:ro" \
    "$POSTGRES_IMAGE" >/dev/null
elif [[ "$DB_KIND" == sqlserver ]]; then
  DB_INTERNAL_PORT=1433
  # 内存上限按 SQL Server 的最低要求（2 GB）留余量
  docker_cmd run -d --name "$DB_CONTAINER" --label "$LABEL" --platform linux/amd64 --memory 2560m \
    --env-file "$RUN_DIR/db.env" -p 127.0.0.1::1433 "$SQLSERVER_IMAGE" >/dev/null
else
  DB_INTERNAL_PORT=3306
  docker_cmd run -d --name "$DB_CONTAINER" --label "$LABEL" --env-file "$RUN_DIR/db.env" -p 127.0.0.1::3306 \
    -v "$INIT_SQL:/docker-entrypoint-initdb.d/ruoyi-vue-pro.sql:ro" -v "$RUN_DIR/zz-peer.sql:/docker-entrypoint-initdb.d/zz-peer.sql:ro" \
    "$MYSQL_IMAGE" --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci >/dev/null
fi
rm -f "$RUN_DIR/db.env"
docker_cmd run -d --name "$REDIS_CONTAINER" --label "$LABEL" -p 127.0.0.1::6379 \
  -v "$RUN_DIR/redis.conf:/usr/local/etc/redis/redis.conf:ro" \
  "$REDIS_IMAGE" redis-server /usr/local/etc/redis/redis.conf >/dev/null
DB_PORT="$(docker_cmd port "$DB_CONTAINER" "$DB_INTERNAL_PORT/tcp" | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
REDIS_PORT="$(docker_cmd port "$REDIS_CONTAINER" 6379/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
[[ -n "$DB_PORT" && -n "$REDIS_PORT" ]] || fail "取不到映射端口"

# sqlcmd_as <登录名> <密码> [参数…]：密码经环境变量传入容器，不出现在命令行；标准输入转给 sqlcmd
sqlcmd_as() {
  local user="$1"
  (export SQLCMDPASSWORD="$2"; shift 2
    docker_cmd exec -i -e SQLCMDPASSWORD "$DB_CONTAINER" /opt/mssql-tools18/bin/sqlcmd -C -S 127.0.0.1 -U "$user" -b -r 1 -f 65001 "$@")
}

# SQL Server：用 sa 建两个库与本轮登录名（在两个库里是 db_owner），再以本轮登录名导入脚本。VIEW SERVER STATE、
# ALTER ANY CONNECTION 只供集成测试查看与断开会话，应用不需要
init_sqlserver() {
  local deadline=$((SECONDS + 240)) name
  until sqlcmd_as sa "$SA_PASSWORD" -l 2 -Q 'SELECT 1' </dev/null >/dev/null 2>&1; do
    [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$DB_CONTAINER" 2>/dev/null)" == "true" ]] || fail "SQL Server 容器已退出"
    (( SECONDS < deadline )) || fail "SQL Server 在 240 秒内没有就绪"
    sleep 1
  done
  {
    printf "CREATE LOGIN [%s] WITH PASSWORD = '%s'\nGO\n" "$DB_USER" "$DB_PASSWORD"
    printf 'GRANT VIEW SERVER STATE TO [%s]\nGRANT ALTER ANY CONNECTION TO [%s]\nGO\n' "$DB_USER" "$DB_USER"
    for name in "$DB_NAME" "$PEER_DB_NAME"; do
      printf 'CREATE DATABASE [%s]\nGO\nUSE [%s]\nGO\n' "$name" "$name"
      printf 'CREATE USER [%s] FOR LOGIN [%s] WITH DEFAULT_SCHEMA = dbo\nALTER ROLE db_owner ADD MEMBER [%s]\nGO\n' "$DB_USER" "$DB_USER" "$DB_USER"
    done
  } | sqlcmd_as sa "$SA_PASSWORD" >"$RUN_DIR/import.log" 2>&1 || { tail -n 20 "$RUN_DIR/import.log" >&2; fail "SQL Server 建库失败"; }
  sqlcmd_as "$DB_USER" "$DB_PASSWORD" -d "$DB_NAME" <"$INIT_SQL" >>"$RUN_DIR/import.log" 2>&1 \
    || { tail -n 20 "$RUN_DIR/import.log" >&2; fail "SQL Server 导入 $INIT_SQL 失败"; }
  # 部署步骤：原样脚本的租户自增值落后于种子数据里已用的租户编号
  sqlcmd_as "$DB_USER" "$DB_PASSWORD" -d "$DB_NAME" -h -1 -W <"$NODE_DIR/scripts/sqlserver-after-import.sql" >&2 \
    || fail "执行 scripts/sqlserver-after-import.sql 失败"
}
if [[ "$DB_KIND" == sqlserver ]]; then
  init_sqlserver
fi

# 经 TCP 查询：PostgreSQL 镜像初始化期间只监听本地套接字，TCP 能连上即初始化脚本已全部执行
db_query() {
  if [[ "$DB_KIND" == postgresql ]]; then
    (export PGPASSWORD="$DB_PASSWORD"; docker_cmd exec -e PGPASSWORD "$DB_CONTAINER" \
      psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -At -v ON_ERROR_STOP=1 -c "$1")
  elif [[ "$DB_KIND" == sqlserver ]]; then
    sqlcmd_as "$DB_USER" "$DB_PASSWORD" -d "$DB_NAME" -h -1 -W -Q "SET NOCOUNT ON; $1" </dev/null
  else
    (export MYSQL_PWD="$DB_PASSWORD"; docker_cmd exec -e MYSQL_PWD "$DB_CONTAINER" \
      mysql --protocol=TCP -h127.0.0.1 -u"$DB_USER" -N -e "$1" "$DB_NAME")
  fi
}

deadline=$((SECONDS + 180))
until db_query 'SELECT COUNT(*) FROM system_tenant' >/dev/null 2>&1; do
  [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$DB_CONTAINER" 2>/dev/null)" == "true" ]] || fail "数据库容器已退出"
  (( SECONDS < deadline )) || fail "数据库在 180 秒内没有就绪"
  sleep 1
done
if [[ "$DB_KIND" == postgresql ]]; then
  DB_VERSION="PostgreSQL $(db_query 'SHOW server_version')"
  # 部署步骤：原样脚本的 system_tenant_seq 落后于种子数据里已用的租户编号，执行部署方的序列校准脚本（只前移，
  # 见 nodejs/AGENTS.md 第 6 节），根 SQL 不改。本轮账号是镜像的初始超级用户，即部署账号。NOTICE 按
  # client_min_messages=warning 不输出，失败时的 ERROR、HINT 照常写到 stderr，便于定位
  (export PGPASSWORD="$DB_PASSWORD" PGOPTIONS='-c client_min_messages=warning'; \
    docker_cmd exec -i -e PGPASSWORD -e PGOPTIONS "$DB_CONTAINER" \
    psql -X -q -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -v ON_ERROR_STOP=1 -f - \
    < "$NODE_DIR/scripts/postgresql-after-import.sql") >/dev/null || fail "执行 scripts/postgresql-after-import.sql 失败"
  DB_SCHEME=postgres
elif [[ "$DB_KIND" == sqlserver ]]; then
  DB_VERSION="SQL Server $(db_query "SELECT CAST(SERVERPROPERTY('ProductVersion') AS varchar(32))")"
  DB_SCHEME=sqlserver
  # 容器用自签名证书
  DB_QUERY='?encrypt=true&trustServerCertificate=true'
else
  DB_VERSION="MySQL $(db_query 'SELECT VERSION()')"
  DB_SCHEME=mysql
fi
log "$DB_VERSION 已就绪（127.0.0.1:${DB_PORT}），Redis 端口 127.0.0.1:$REDIS_PORT"

export YUDAO_TEST_DATABASE_URL="$DB_SCHEME://$DB_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$DB_NAME$DB_QUERY"
export YUDAO_TEST_PEER_DATABASE_URL="$DB_SCHEME://$DB_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$PEER_DB_NAME$DB_QUERY"
export YUDAO_TEST_REDIS_URL="redis://:$REDIS_PASSWORD@127.0.0.1:$REDIS_PORT/0"
cd -- "$NODE_DIR"
node node_modules/vitest/vitest.mjs run -c vitest.integration.config.ts "$@"
SUCCEEDED=1
