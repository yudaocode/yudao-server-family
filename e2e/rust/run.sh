#!/usr/bin/env bash
# Rust 服务的 HTTP E2E 入口。用法见 --help。
set -euo pipefail

usage() {
  cat <<'EOF'
用法：e2e/rust/run.sh [选项]

运行 Rust 服务的 HTTP E2E（首批只有 HTTP 用例，没有浏览器用例）。每次运行：
  1. 在指定的 Docker context 新建专用的数据库（见 --db）与 Redis 容器，只绑定
     127.0.0.1 的随机端口，库名、账号、密码随机生成，用仓库根 sql/ 对应的 ruoyi-vue-pro.sql 初始化；
  2. 用白名单环境（env -i，只传 PATH、HOME、LANG、本脚本构造的连接串和 --server-env）启动已构建的
     yudao-server，监听 127.0.0.1:0，由服务自己取随机端口，脚本从服务日志读出实际地址；
     不读取、不传递调用方的 YUDAO_*、RUST_LOG 与 YUDAO_TEST_* 连接串；
  3. 用 Python 标准库运行 e2e/tests 和 e2e/rust 的用例，只通过 HTTP 访问服务，测试数据由用例写入；
  4. 无论成功失败，停止本轮启动的服务，删除本轮创建的两个容器及其匿名卷。

--instances 2 时用同一份库与 Redis 再启动一个服务实例，地址以 E2E_BASE_URL_2 传给用例，
配合 --server-env YUDAO_WEBSOCKET_SENDER_TYPE=redis 等验证多实例推送（test_push_cluster.py）；
服务需带对应的 cargo 特性构建，如 cargo build -p yudao-server --features ws-redis。

先构建服务：(cd rust && cargo build -p yudao-server)

选项：
  --server-bin PATH       服务可执行文件，默认 rust/target/debug/yudao-server
  --docker-context NAME   Docker context，默认 desktop-linux；忽略 DOCKER_HOST、DOCKER_CONTEXT
  --db KIND               数据库：mysql（默认）、mariadb、tidb、oceanbase、postgresql、polardb、kingbase、highgo、
                          opengauss、mogdb、gaussdb 或 vastbase
  --mysql-image IMAGE     MySQL 镜像，默认 mysql:8.4 或 mariadb:11.4
  --postgres-image IMAGE  PostgreSQL 镜像，默认 postgres:17-alpine
  --tidb-image IMAGE      TiDB 镜像，默认 pingcap/tidb:v8.5.8，使用 MySQL 初始化脚本
  --kingbase-image IMAGE  金仓 PG 模式镜像，默认按 Docker 架构选本地 V009R001C001B0025
  --redis-image IMAGE     Redis 镜像，默认 redis:7-alpine
  --file-storage          启动本轮独立的 MinIO、FTP、SFTP 服务
  --server-env KEY=VALUE  追加给服务的环境变量（只允许 YUDAO_ 开头的非连接串配置），可重复
  --instances N           服务实例数，1（默认）或 2
  --rust-log FILTER       服务的日志级别，默认 info（不继承调用方的 RUST_LOG）
  --keep-logs             成功时也保留本轮日志（失败时总是保留）
  --pattern GLOB          用例文件名模式，默认 test_*.py（代码生成原生后端验收用 codegen_native_*.py，见
                          e2e/rust/codegen_native.sh）
  --init-sql-dir DIR      导入根 SQL 后、启动服务前在本轮库执行 DIR/<数据库名>.sql（如探测表）
  --output-dir DIR        用例产出的目录（已存在），以 E2E_OUTPUT_DIR 传给用例进程
  -h, --help              显示本说明

外置文件存储（可选）：调用方环境里的 E2E_FTP_URL、E2E_SFTP_URL、E2E_S3_URL 原样传给用例进程（不传给服务），
  格式同 rust/server/tests/file_storage.rs 文件头；未设置时对应用例跳过并注明原因。
本地 SMTP（可选）：E2E_MAILPIT_URL=主机:SMTP端口,http://主机:API端口，指向明文 + AUTH 的 Mailpit
  （MP_SMTP_AUTH_ACCEPT_ANY、MP_SMTP_AUTH_ALLOW_INSECURE），同样只传给用例进程；未设置时邮件发送用例跳过。

依赖：bash、docker、python3（3.9 及以上）。
超时：数据库初始化 180 秒，服务启动 30 秒，超时即失败。
日志：e2e/rust/target/runs/<run-id>/（server.log、第二个实例的 server-2.log、db.log、redis.log）。
EOF
}

E2E_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$E2E_DIR/../.." && pwd)"
SERVER_BIN="$REPO_ROOT/rust/target/debug/yudao-server"
DOCKER_CONTEXT_NAME="desktop-linux"
DB_KIND="mysql"
MYSQL_IMAGE=""
POSTGRES_IMAGE="postgres:17-alpine"
KINGBASE_IMAGE=""
TIDB_IMAGE="pingcap/tidb:v8.5.8"
REDIS_IMAGE="redis:7-alpine"
FILE_STORAGE=0
SERVER_ENV=()
SERVER_RUST_LOG="info"
KEEP_LOGS=0
DB_TIMEOUT_SECONDS=180
INSTANCES=1
SERVER_TIMEOUT_SECONDS=30
TEST_PATTERN="test_*.py"
INIT_SQL_DIR=""
OUTPUT_DIR=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --server-bin) SERVER_BIN="${2:?--server-bin 需要参数}"; shift 2 ;;
    --docker-context) DOCKER_CONTEXT_NAME="${2:?--docker-context 需要参数}"; shift 2 ;;
    --db)
      DB_KIND="${2:?--db 需要参数}"
      [[ "$DB_KIND" =~ ^(mysql|mariadb|tidb|oceanbase|postgresql|polardb|kingbase|highgo|opengauss|mogdb|gaussdb|vastbase)$ ]] || { echo "--db 不支持 ${DB_KIND}（见 --help）" >&2; exit 2; }
      shift 2 ;;
    --mysql-image) MYSQL_IMAGE="${2:?--mysql-image 需要参数}"; shift 2 ;;
    --postgres-image) POSTGRES_IMAGE="${2:?--postgres-image 需要参数}"; shift 2 ;;
    --tidb-image) TIDB_IMAGE="${2:?--tidb-image 需要参数}"; shift 2 ;;
    --kingbase-image) KINGBASE_IMAGE="${2:?--kingbase-image 需要参数}"; shift 2 ;;
    --redis-image) REDIS_IMAGE="${2:?--redis-image 需要参数}"; shift 2 ;;
    --file-storage) FILE_STORAGE=1; shift ;;
    --server-env)
      entry="${2:?--server-env 需要参数}"
      case "$entry" in
        YUDAO_DATABASE_URL=*|YUDAO_REDIS_URL=*|YUDAO_SERVER_ADDR=*|YUDAO_TEST_*) echo "--server-env 不允许覆盖连接配置：${entry%%=*}" >&2; exit 2 ;;
        YUDAO_*=*) SERVER_ENV+=("$entry") ;;
        *) echo "--server-env 只接受 YUDAO_ 开头的 KEY=VALUE：$entry" >&2; exit 2 ;;
      esac
      shift 2 ;;
    --rust-log) SERVER_RUST_LOG="${2:?--rust-log 需要参数}"; shift 2 ;;
    --instances)
      INSTANCES="${2:?--instances 需要参数}"
      [[ "$INSTANCES" == 1 || "$INSTANCES" == 2 ]] || { echo "--instances 只能是 1 或 2" >&2; exit 2; }
      shift 2 ;;
    --keep-logs) KEEP_LOGS=1; shift ;;
    --pattern) TEST_PATTERN="${2:?--pattern 需要参数}"; shift 2 ;;
    --init-sql-dir) INIT_SQL_DIR="${2:?--init-sql-dir 需要参数}"; shift 2 ;;
    --output-dir) OUTPUT_DIR="${2:?--output-dir 需要参数}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数：$1（见 --help）" >&2; exit 2 ;;
  esac
done

# 强隔离：本轮只使用自己构造的库连接
unset YUDAO_DATABASE_URL YUDAO_REDIS_URL YUDAO_TEST_DATABASE_URL YUDAO_TEST_REDIS_URL

log() { printf '[e2e] %s\n' "$*" >&2; }
fail() { log "失败：$*"; exit 1; }

# 固定 Docker context，避免环境变量把命令发到其它节点（DOCKER_CONFIG 也会改变 context 的来源）
docker_cmd() {
  env -u DOCKER_HOST -u DOCKER_CONTEXT -u DOCKER_TLS_VERIFY -u DOCKER_CERT_PATH -u DOCKER_CONFIG \
    docker --context "$DOCKER_CONTEXT_NAME" "$@"
}

rand_hex() { python3 -I -c 'import secrets, sys; print(secrets.token_hex(int(sys.argv[1])))' "$1"; }

# 不经代理请求本机服务，输出 HTTP 状态码；连不上输出 000
http_status() {
  python3 -I - "$1" <<'PY'
import sys
import urllib.error
import urllib.request

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    with opener.open(sys.argv[1], timeout=2) as response:
        print(response.status)
except urllib.error.HTTPError as error:
    print(error.code)
except Exception:
    print("000")
PY
}

source "$REPO_ROOT/e2e/support/kingbase.sh"
source "$REPO_ROOT/e2e/support/compatible-db.sh"
if [[ "$DB_KIND" =~ ^(highgo|opengauss|oceanbase|mogdb|gaussdb|vastbase|polardb)$ ]]; then
  configure_compatible_db
elif [[ "$DB_KIND" == kingbase ]]; then
  INIT_SQL="$REPO_ROOT/sql/kingbase/ruoyi-vue-pro.sql"
  DB_IMAGE="${KINGBASE_IMAGE:-$(kingbase_image)}"
elif [[ "$DB_KIND" == postgresql ]]; then
  INIT_SQL="$REPO_ROOT/sql/postgresql/ruoyi-vue-pro.sql"
  DB_IMAGE="$POSTGRES_IMAGE"
else
  INIT_SQL="$REPO_ROOT/sql/mysql/ruoyi-vue-pro.sql"
  if [[ "$DB_KIND" == tidb ]]; then
    source "$REPO_ROOT/e2e/support/tidb.sh"
    DB_IMAGE="$TIDB_IMAGE"
  elif [[ "$DB_KIND" == mariadb ]]; then
    DB_IMAGE="${MYSQL_IMAGE:-mariadb:11.4}"
  else
    DB_IMAGE="${MYSQL_IMAGE:-mysql:8.4}"
  fi
fi

[[ -x "$SERVER_BIN" ]] || fail "找不到服务可执行文件 ${SERVER_BIN}，先执行 (cd rust && cargo build -p yudao-server)"
[[ -f "$INIT_SQL" ]] || fail "找不到初始化脚本 $INIT_SQL"
if [[ -n "$INIT_SQL_DIR" ]]; then
  EXTRA_SQL="$(cd -- "$INIT_SQL_DIR" && pwd)/$DB_KIND.sql"
  [[ -f "$EXTRA_SQL" ]] || fail "找不到 $EXTRA_SQL"
fi
if [[ -n "$OUTPUT_DIR" ]]; then
  [[ -d "$OUTPUT_DIR" ]] || fail "--output-dir 不存在：$OUTPUT_DIR"
  OUTPUT_DIR="$(cd -- "$OUTPUT_DIR" && pwd)"
fi
command -v docker >/dev/null || fail "找不到 docker"
command -v python3 >/dev/null || fail "找不到 python3"
docker_cmd version --format '{{.Server.Version}}' >/dev/null 2>&1 \
  || fail "Docker context $DOCKER_CONTEXT_NAME 不可用"

RUN_HEX="$(rand_hex 4)"
RUN_ID="$(date +%Y%m%d%H%M%S)-$RUN_HEX"
RUN_DIR="$E2E_DIR/target/runs/$RUN_ID"
CONTAINER_NAME="yudao-family-e2e-rust-$RUN_HEX"
RUN_LABEL="yudao-server-family.e2e-run=$RUN_ID"
DB_NAME="yudao_e2e_$(rand_hex 4)"
DB_USER="e2e_$(rand_hex 4)"
configure_db_client
CONTAINER_ID=""
TIDB_CLIENT_ID=""
REDIS_CONTAINER_NAME="yudao-family-e2e-rust-redis-$RUN_HEX"
REDIS_CONTAINER_ID=""
REDIS_PASSWORD="$(rand_hex 16)"
SERVER_PID=""
SERVER_PID_2=""
CLICK_PID=""
PICTURE_PID=""
SOCIAL_PID=""
BASE_URL_2=""
SUCCEEDED=0

mkdir -p "$RUN_DIR"
chmod 700 "$RUN_DIR"
ENV_FILE="$RUN_DIR/db.env"
# Redis 密码写在只读挂载的配置文件里，不出现在容器命令行
REDIS_CONF="$RUN_DIR/redis.conf"
(
  umask 022
  printf 'requirepass %s\nsave ""\nappendonly no\n' "$REDIS_PASSWORD" >"$REDIS_CONF"
)
(
  umask 077
  if [[ "$DB_KIND" == postgresql ]]; then
    {
      echo "POSTGRES_DB=$DB_NAME"
      echo "POSTGRES_USER=$DB_USER"
      echo "POSTGRES_PASSWORD=$DB_PASSWORD"
    } >"$ENV_FILE"
  elif [[ "$DB_KIND" == mysql || "$DB_KIND" == mariadb ]]; then
    {
      echo "MYSQL_ROOT_PASSWORD=$(rand_hex 16)"
      echo "MYSQL_DATABASE=$DB_NAME"
      echo "MYSQL_USER=$DB_USER"
      echo "MYSQL_PASSWORD=$DB_PASSWORD"
    } >"$ENV_FILE"
  fi
)

cleanup() {
  local status=$?
  trap - EXIT INT TERM
  cleanup_storage
  # set -u 等错误退出时 $? 可能为 0，以是否走到末尾为准
  if [[ $SUCCEEDED -ne 1 && $status -eq 0 ]]; then
    status=1
  fi
  local pid
  for pid in "$SERVER_PID" "$SERVER_PID_2" "$CLICK_PID" "$PICTURE_PID"; do
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      # 服务处理 SIGINT 后优雅退出；5 秒内没退出再强制结束
      kill -INT "$pid" 2>/dev/null || true
      for _ in 1 2 3 4 5 6 7 8 9 10; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.5
      done
      kill -9 "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
      log "已停止服务 pid=$pid"
    fi
  done
  if [[ -n "$SOCIAL_PID" ]]; then
    kill -TERM "$SOCIAL_PID" 2>/dev/null || true
    wait "$SOCIAL_PID" 2>/dev/null || true
  fi
  if [[ "$DB_KIND" == tidb ]]; then
    cleanup_tidb_client
  fi
  if [[ -z "$CONTAINER_ID" ]]; then
    # docker run 中途失败时按本轮唯一的名称和标签查找，避免误删其它容器
    CONTAINER_ID="$(docker_cmd ps -aq --filter "name=^/${CONTAINER_NAME}$" --filter "label=$RUN_LABEL" 2>/dev/null || true)"
  fi
  if [[ -n "$CONTAINER_ID" ]]; then
    docker_cmd logs "$CONTAINER_ID" >"$RUN_DIR/db.log" 2>&1 || true
    if docker_cmd rm -f -v "$CONTAINER_ID" >/dev/null; then
      log "已删除容器 $CONTAINER_NAME"
    else
      log "警告：删除容器 $CONTAINER_NAME 失败，请手动处理"
    fi
  fi
  if [[ -z "$REDIS_CONTAINER_ID" ]]; then
    REDIS_CONTAINER_ID="$(docker_cmd ps -aq --filter "name=^/${REDIS_CONTAINER_NAME}$" --filter "label=$RUN_LABEL" 2>/dev/null || true)"
  fi
  if [[ -n "$REDIS_CONTAINER_ID" ]]; then
    docker_cmd logs "$REDIS_CONTAINER_ID" >"$RUN_DIR/redis.log" 2>&1 || true
    if docker_cmd rm -f -v "$REDIS_CONTAINER_ID" >/dev/null; then
      log "已删除容器 $REDIS_CONTAINER_NAME"
    else
      log "警告：删除容器 $REDIS_CONTAINER_NAME 失败，请手动处理"
    fi
  fi
  rm -f "$ENV_FILE" "$REDIS_CONF"
  if [[ $status -eq 0 && $KEEP_LOGS -eq 0 ]]; then
    rm -rf "$RUN_DIR"
  else
    log "日志保留在 $RUN_DIR"
  fi
  exit "$status"
}
source "$REPO_ROOT/e2e/support/storage.sh"
trap cleanup EXIT
if [[ $FILE_STORAGE -eq 1 ]]; then start_file_storage; fi
trap 'exit 130' INT
trap 'exit 143' TERM

log "run-id=$RUN_ID docker-context=$DOCKER_CONTEXT_NAME db=${DB_PRODUCT:-$DB_KIND} image=$DB_IMAGE"
if [[ -n "$DB_STARTER" ]]; then
  "$DB_STARTER"
elif [[ "$DB_KIND" == kingbase ]]; then
  start_kingbase
elif [[ "$DB_KIND" == tidb ]]; then
  start_tidb
elif [[ "$DB_KIND" == postgresql ]]; then
  CONTAINER_ID="$(docker_cmd run -d \
    --name "$CONTAINER_NAME" --label "$RUN_LABEL" \
    --env-file "$ENV_FILE" \
    -p 127.0.0.1::5432 \
    -v "$INIT_SQL:/docker-entrypoint-initdb.d/ruoyi-vue-pro.sql:ro" \
    "$DB_IMAGE")"
  DB_PORT="$(docker_cmd port "$CONTAINER_ID" 5432/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
else
  CONTAINER_ID="$(docker_cmd run -d \
    --name "$CONTAINER_NAME" --label "$RUN_LABEL" \
    --env-file "$ENV_FILE" \
    -p 127.0.0.1::3306 \
    -v "$INIT_SQL:/docker-entrypoint-initdb.d/ruoyi-vue-pro.sql:ro" \
    "$DB_IMAGE" --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci)"
  DB_PORT="$(docker_cmd port "$CONTAINER_ID" 3306/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
fi
[[ -n "$DB_PORT" ]] || fail "取不到数据库映射端口"
log "数据库容器 ${CONTAINER_NAME} 已创建，端口 127.0.0.1:${DB_PORT}，等待初始化"

# 用本轮账号在容器内执行一条查询（经 TCP）；用法：db_query <SQL>
db_query() {
  if [[ "$DB_KIND" =~ ^(postgresql|kingbase|highgo|opengauss)$ ]]; then
    (export PGPASSWORD="$DB_PASSWORD"; docker_cmd exec -e PGPASSWORD "$CONTAINER_ID" \
      psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -At -v ON_ERROR_STOP=1 -c "$1")
  else
    (export MYSQL_PWD="$DB_PASSWORD"; docker_cmd exec -e MYSQL_PWD "${TIDB_CLIENT_ID:-$CONTAINER_ID}" \
      "$MYSQL_CLIENT" --protocol=TCP -h127.0.0.1 -u"$DB_USER" -N -e "$1" "$DB_NAME")
  fi
}

# 初始化阶段的临时实例不开 TCP；能经 TCP 用本轮账号查到 system_tenant 才算就绪
deadline=$((SECONDS + DB_TIMEOUT_SECONDS))
until db_query "SELECT COUNT(*) FROM system_tenant" >/dev/null 2>&1; do
  if [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$CONTAINER_ID" 2>/dev/null)" != "true" ]]; then
    docker_cmd logs --tail 30 "$CONTAINER_ID" >&2 || true
    fail "数据库容器已退出"
  fi
  if (( SECONDS >= deadline )); then
    docker_cmd logs --tail 30 "$CONTAINER_ID" >&2 || true
    fail "数据库在 ${DB_TIMEOUT_SECONDS} 秒内没有就绪"
  fi
  sleep 1
done
if [[ "$DB_KIND" =~ ^(kingbase|highgo|opengauss)$ ]]; then
  DB_VERSION="$(db_query 'SELECT version()')"
elif [[ "$DB_KIND" == postgresql ]]; then
  DB_VERSION="PostgreSQL $(db_query 'SHOW server_version')"
else
  DB_VERSION="$DB_KIND $(db_query 'SELECT VERSION()')"
fi
log "${DB_PRODUCT:-$DB_KIND}：$DB_VERSION 已就绪"
source "$REPO_ROOT/e2e/support/job-fixture.sh"
seed_startup_job db_query "$DB_KIND"
# 按部署步骤执行 rust/deploy/postgresql-after-import.sql：原样 PostgreSQL 脚本的 system_tenant_seq 从 167 开始，
# 而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色，不执行时首次经接口新建租户报 1_002_002_001。
# 脚本只前移序列、可重复执行，根 SQL 不改（见 rust/AGENTS.md 第 8 节）；此时服务尚未启动，没有其它写入方。
if [[ "$DB_KIND" == opengauss ]]; then
  opengauss_after_import db_query
elif [[ "$DB_KIND" =~ ^(postgresql|kingbase|highgo)$ ]]; then
  (export PGPASSWORD="$DB_PASSWORD"; docker_cmd exec -i -e PGPASSWORD "$CONTAINER_ID" \
    psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -At -q -v ON_ERROR_STOP=1 -f - \
    < "$REPO_ROOT/rust/deploy/postgresql-after-import.sql") >/dev/null || fail "执行 postgresql-after-import.sql 失败"
  log "已执行 postgresql-after-import.sql，system_tenant_seq 为 $(db_query 'SELECT last_value FROM system_tenant_seq')，新建租户不落在种子记录的租户编号上"
fi
if [[ -n "$INIT_SQL_DIR" ]]; then
  if [[ "$DB_KIND" =~ ^(postgresql|kingbase|highgo|opengauss)$ ]]; then
    (export PGPASSWORD="$DB_PASSWORD"; docker_cmd exec -i -e PGPASSWORD "$CONTAINER_ID" \
      psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -At -q -v ON_ERROR_STOP=1 -f - \
      < "$EXTRA_SQL") >/dev/null || fail "执行 $EXTRA_SQL 失败"
  else
    (export MYSQL_PWD="$DB_PASSWORD"; docker_cmd exec -i -e MYSQL_PWD "${TIDB_CLIENT_ID:-$CONTAINER_ID}" \
      "$MYSQL_CLIENT" --protocol=TCP -h127.0.0.1 -u"$DB_USER" --default-character-set=utf8mb4 "$DB_NAME" \
      < "$EXTRA_SQL") >/dev/null || fail "执行 $EXTRA_SQL 失败"
  fi
  log "已执行 $EXTRA_SQL"
fi
if [[ "$DB_KIND" =~ ^(postgresql|kingbase|highgo|opengauss)$ ]]; then
  DATABASE_URL="postgres://$DB_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$DB_NAME"
else
  DATABASE_URL="mysql://$DB_URL_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$DB_NAME"
fi

REDIS_CONTAINER_ID="$(docker_cmd run -d \
  --name "$REDIS_CONTAINER_NAME" --label "$RUN_LABEL" \
  -p 127.0.0.1::6379 \
  -v "$REDIS_CONF:/usr/local/etc/redis/redis.conf:ro" \
  "$REDIS_IMAGE" redis-server /usr/local/etc/redis/redis.conf)"
REDIS_PORT="$(docker_cmd port "$REDIS_CONTAINER_ID" 6379/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
[[ -n "$REDIS_PORT" ]] || fail "取不到 Redis 映射端口"
deadline=$((SECONDS + 30))
until [[ "$( (export REDISCLI_AUTH="$REDIS_PASSWORD"; docker_cmd exec -e REDISCLI_AUTH "$REDIS_CONTAINER_ID" redis-cli ping) 2>/dev/null)" == "PONG" ]]; do
  (( SECONDS < deadline )) || fail "Redis 在 30 秒内没有就绪"
  sleep 0.5
done
REDIS_VERSION="$( (export REDISCLI_AUTH="$REDIS_PASSWORD"; docker_cmd exec -e REDISCLI_AUTH "$REDIS_CONTAINER_ID" redis-cli info server) | sed -n 's/^redis_version:\(.*\)\r*$/\1/p' | tr -d '\r')"
log "Redis ${REDIS_VERSION} 已就绪，端口 127.0.0.1:${REDIS_PORT}"

# 仅绑定宿主环回地址。服务只接收端口，Host 仍为各社交平台的原域名。
SOCIAL_FAKE_PORT_FILE="$RUN_DIR/social-fake.port"
python3 -I -B "$REPO_ROOT/e2e/support/social_fake.py" "$SOCIAL_FAKE_PORT_FILE" </dev/null >"$RUN_DIR/social-fake.log" 2>&1 &
SOCIAL_PID=$!
# 负载高时 Python 启动可能超过 10 秒；进程已退出时立即失败并输出日志，不等到期限
deadline=$((SECONDS + 60))
until [[ -s "$SOCIAL_FAKE_PORT_FILE" ]]; do
  if ! kill -0 "$SOCIAL_PID" 2>/dev/null; then
    tail -n 30 "$RUN_DIR/social-fake.log" >&2 || true
    fail "社交平台替身已退出"
  fi
  (( SECONDS < deadline )) || fail "社交平台替身在 60 秒内没有就绪"
  sleep 0.2
done
SOCIAL_FAKE_PORT="$(cat "$SOCIAL_FAKE_PORT_FILE")"
log "社交平台替身 127.0.0.1:$SOCIAL_FAKE_PORT 已就绪"

# 白名单环境：调用方的其它变量（YUDAO_*、RUST_LOG、代理等）不传给服务。
# 用法：start_server <日志文件>；设置 STARTED_PID
start_server() {
  env -i \
    PATH="/usr/bin:/bin:/usr/sbin:/sbin" HOME="$RUN_DIR" LANG="${LANG:-C.UTF-8}" \
    YUDAO_DATABASE_URL="$DATABASE_URL" \
    YUDAO_REDIS_URL="redis://:$REDIS_PASSWORD@127.0.0.1:$REDIS_PORT/0" \
    YUDAO_TEST_SOCIAL_PORT="$SOCIAL_FAKE_PORT" \
    YUDAO_SERVER_ADDR="127.0.0.1:0" \
    RUST_LOG="$SERVER_RUST_LOG" \
    "${SERVER_ENV[@]+"${SERVER_ENV[@]}"}" \
    ${2:+"YUDAO_CAPTCHA_TYPE=$2"} "$SERVER_BIN" </dev/null >"$1" 2>&1 &
  STARTED_PID=$!
}

# 用法：wait_server <pid> <日志文件>；就绪后设置 READY_URL
wait_server() {
  local pid=$1 server_log=$2 app_addr
  local deadline=$((SECONDS + SERVER_TIMEOUT_SECONDS))
  READY_URL=""
  until [[ -n "$READY_URL" && "$(http_status "$READY_URL/admin-api/system/tenant/get-id-by-name?name=")" == "200" ]]; do
    # 日志文件由后台子进程的重定向创建，负载高时可能晚于这里出现；没有时下一轮再读
    if [[ -z "$READY_URL" && -f "$server_log" ]]; then
      app_addr="$(sed -n 's/.*开始监听.*addr=\(127\.0\.0\.1:[0-9][0-9]*\).*/\1/p' "$server_log" | head -n 1)"
      [[ -n "$app_addr" ]] && READY_URL="http://$app_addr" && log "服务 pid=$pid 监听 $READY_URL"
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
      tail -n 30 "$server_log" >&2 || true
      fail "服务进程 pid=$pid 已退出"
    fi
    if (( SECONDS >= deadline )); then
      tail -n 30 "$server_log" >&2 || true
      fail "服务 pid=$pid 在 ${SERVER_TIMEOUT_SECONDS} 秒内没有就绪"
    fi
    sleep 0.5
  done
}

start_server "$RUN_DIR/server.log"
SERVER_PID=$STARTED_PID
log "服务 pid=$SERVER_PID 启动中，等待监听地址"
wait_server "$SERVER_PID" "$RUN_DIR/server.log"
BASE_URL=$READY_URL
if [[ $INSTANCES -eq 2 ]]; then
  start_server "$RUN_DIR/server-2.log"
  SERVER_PID_2=$STARTED_PID
  log "第二个服务实例 pid=$SERVER_PID_2 启动中"
  wait_server "$SERVER_PID_2" "$RUN_DIR/server-2.log"
  BASE_URL_2=$READY_URL
fi
CLICK_URL=""
PICTURE_URL=""
if [[ "$TEST_PATTERN" == "test_*.py" || "$TEST_PATTERN" == "test_captcha_modes.py" ]]; then
  start_server "$RUN_DIR/click.log" clickWord
  CLICK_PID=$STARTED_PID
  start_server "$RUN_DIR/picture.log" pictureWord
  PICTURE_PID=$STARTED_PID
  wait_server "$CLICK_PID" "$RUN_DIR/click.log"
  CLICK_URL=$READY_URL
  wait_server "$PICTURE_PID" "$RUN_DIR/picture.log"
  PICTURE_URL=$READY_URL
fi
log "服务已就绪，开始运行用例"

# 用例进程同样只拿白名单环境：PATH（docker、openssl、htpasswd）、HOME（docker context 配置）与 E2E_*
(
  cd -- "$E2E_DIR"
  env -i PATH="$PATH" HOME="$HOME" LANG="${LANG:-C.UTF-8}" \
    E2E_SOCIAL_FAKE_URL="http://127.0.0.1:$SOCIAL_FAKE_PORT" \
    E2E_BASE_URL="$BASE_URL" \
    E2E_DB_PORT="$DB_PORT" \
    E2E_BASE_URL_CLICK_WORD="$CLICK_URL" \
    E2E_BASE_URL_PICTURE_WORD="$PICTURE_URL" \
    E2E_BASE_URL_2="${BASE_URL_2:-$CLICK_URL}" \
    E2E_DOCKER_CONTEXT="$DOCKER_CONTEXT_NAME" \
    E2E_DB_KIND="$DB_KIND" \
    E2E_DB_CONTAINER="${TIDB_CLIENT_ID:-$CONTAINER_ID}" \
    E2E_DB_NAME="$DB_NAME" \
    E2E_DB_USER="$DB_USER" \
    E2E_DB_PASSWORD="$DB_PASSWORD" \
    E2E_REDIS_CONTAINER="$REDIS_CONTAINER_ID" \
    E2E_REDIS_PASSWORD="$REDIS_PASSWORD" \
    E2E_SERVER_ENV="$(printf '%s\n' "${SERVER_ENV[@]+"${SERVER_ENV[@]}"}")" \
    E2E_FTP_URL="${E2E_FTP_URL:-}" \
    E2E_SFTP_URL="${E2E_SFTP_URL:-}" \
    E2E_S3_URL="${E2E_S3_URL:-}" \
    E2E_MAILPIT_URL="${E2E_MAILPIT_URL:-}" \
    E2E_OUTPUT_DIR="$OUTPUT_DIR" \
    E2E_SERVER_BIN="$SERVER_BIN" \
    "${FILE_STORAGE_ENV[@]+"${FILE_STORAGE_ENV[@]}"}" \
    E2E_NATIVE="${E2E_NATIVE:-}" E2E_ONLY="${E2E_ONLY:-}" python3 -I -B "$REPO_ROOT/e2e/run_tests.py" rust --pattern "$TEST_PATTERN"
)
SUCCEEDED=1
log "全部用例通过（${DB_PRODUCT:-$DB_KIND}：${DB_VERSION}，Redis ${REDIS_VERSION}）"
