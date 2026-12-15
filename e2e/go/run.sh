#!/usr/bin/env bash
# Go 服务的 HTTP E2E 入口。用法见 --help。
set -euo pipefail

usage() {
  cat <<'EOF'
用法：e2e/go/run.sh [选项]

运行 Go 服务的 HTTP E2E（当前只有 HTTP 用例，没有浏览器用例）。每次运行：
  1. 用本机 Go 构建 go/cmd/server（-mod=readonly，依赖以 go.sum 为准），产物放在本轮日志目录；
     传 --server-bin 时直接使用该文件、不构建；
  2. 在指定的 Docker context 新建专用的数据库（MySQL 或 PostgreSQL，见 --db）与 Redis 容器，只绑定
     127.0.0.1 的随机端口，库名、账号、密码随机生成，用仓库根 sql/mysql/ruoyi-vue-pro.sql 或
     sql/postgresql/ruoyi-vue-pro.sql（只读挂载，不复制、不改写）初始化；PostgreSQL 导入后按部署步骤执行
     go/deploy/postgresql-after-import.sql，把 system_tenant_seq 推过已用的最大租户编号（原样脚本从 167
     开始，与种子角色的租户编号重叠；只前移、可重复执行）；
  3. 用白名单环境（env -i，只传 PATH、HOME、LANG、本脚本构造的连接串和 --server-env）在同一份库与 Redis
     上启动三个服务实例，验证码类型分别为 blockPuzzle（主实例）、clickWord、pictureWord；均监听
     127.0.0.1:0，由服务自己取随机端口，脚本从服务日志读出实际地址；不读取、不传递调用方的 YUDAO_* 变量；
  4. 用 Python 标准库运行 e2e/go/test_*.py，只通过 HTTP 访问服务，测试数据由用例现场写入；
     test_app_shutdown.py 用同样的白名单环境在同一份库与 Redis 上另起一个临时实例，发 SIGTERM 验证停止顺序，
     日志为本轮目录下的 shutdown-*.log；
  5. 无论成功失败，停止本轮启动的服务，删除本轮创建的两个容器及其匿名卷（按本轮唯一名称与标签查找）。

选项：
  --server-bin PATH       已构建的服务可执行文件；不传时现场构建
  --docker-context NAME   Docker context，默认 desktop-linux；忽略 DOCKER_HOST、DOCKER_CONTEXT
  --db KIND               数据库：mysql（默认）或 postgresql
  --mysql-image IMAGE     MySQL 镜像，默认 mysql:8.4
  --postgres-image IMAGE  PostgreSQL 镜像，默认 postgres:17-alpine
  --redis-image IMAGE     Redis 镜像，默认 redis:7-alpine
  --server-env KEY=VALUE  追加给三个服务实例的环境变量（只允许 YUDAO_ 开头的非连接串配置，
                          不能覆盖 YUDAO_CAPTCHA_TYPE、YUDAO_LOG_LEVEL），可重复；值可以含空格，
                          不能含换行。例如 --server-env YUDAO_CAPTCHA_ENABLE=false 时用例按关闭验证码断言
  --log-level LEVEL       服务日志级别 debug/info/warn/error（不区分大小写），默认 info；
                          服务的「开始监听」一行固定输出，任何级别都能发现随机端口
  --test-pattern GLOB     只运行匹配的用例文件，默认 test_*.py；只允许 test_ 开头、.py 结尾、
                          中间是字母数字、下划线与 *（例如 test_infra_file_storage.py）
  --file-storage          另建本轮专用的 MinIO（S3）、SFTP、FTP（被动模式）容器（只绑 127.0.0.1 随机端口、
                          凭据随机、经 --env-file 与只读挂载传入），地址与凭据以 E2E_FILE_* 传给用例进程，
                          结束时与数据库容器一起删除；不传时 test_infra_file_storage.py 的用例跳过
  --raw-import            只用于 --db postgresql：导入后不执行 postgresql-after-import.sql，序列保持原样导入的状态，
                          用例进程收到 E2E_RAW_IMPORT=1；配合 --test-pattern test_tenant_sequence.py 做原样导入对照
                          （其它经接口建租户的用例在原样序列上会报 1_002_002_001）
  --keep-logs             成功时也保留本轮日志（失败时总是保留）
  -h, --help              显示本说明

依赖：bash、docker、python3（3.9 及以上）、openssl、htpasswd；现场构建时还需要 go（PATH 中没有时用
  /opt/homebrew/bin/go），以 GOTOOLCHAIN=local 构建，不自动下载工具链。
超时：数据库初始化 180 秒，服务启动 30 秒，超时即失败。
日志：e2e/go/target/runs/<run-id>/（build.log、server-block-puzzle.log、server-click-word.log、
  server-picture-word.log、unittest.log、db.log、redis.log）。
EOF
}

E2E_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$E2E_DIR/../.." && pwd)"
SERVER_BIN=""
DOCKER_CONTEXT_NAME="desktop-linux"
DB_KIND="mysql"
MYSQL_IMAGE="mysql:8.4"
POSTGRES_IMAGE="postgres:17-alpine"
REDIS_IMAGE="redis:7-alpine"
SERVER_ENV=()
SERVER_LOG_LEVEL="info"
TEST_PATTERN="test_*.py"
FILE_STORAGE=0
MINIO_IMAGE="minio/minio:RELEASE.2024-05-28T17-19-04Z"
SFTP_IMAGE="atmoz/sftp:latest"
FTP_IMAGE="delfer/alpine-ftp-server:latest"
KEEP_LOGS=0
RAW_IMPORT=0
DB_TIMEOUT_SECONDS=180
SERVER_TIMEOUT_SECONDS=30

while [[ $# -gt 0 ]]; do
  case "$1" in
    --server-bin) SERVER_BIN="${2:?--server-bin 需要参数}"; shift 2 ;;
    --docker-context) DOCKER_CONTEXT_NAME="${2:?--docker-context 需要参数}"; shift 2 ;;
    --db)
      DB_KIND="${2:?--db 需要参数}"
      [[ "$DB_KIND" == mysql || "$DB_KIND" == postgresql ]] || { echo "--db 只能是 mysql 或 postgresql" >&2; exit 2; }
      shift 2 ;;
    --mysql-image) MYSQL_IMAGE="${2:?--mysql-image 需要参数}"; shift 2 ;;
    --postgres-image) POSTGRES_IMAGE="${2:?--postgres-image 需要参数}"; shift 2 ;;
    --redis-image) REDIS_IMAGE="${2:?--redis-image 需要参数}"; shift 2 ;;
    --server-env)
      entry="${2:?--server-env 需要参数}"
      case "$entry" in
        *$'\n'*|*$'\r'*)
          echo "--server-env 的值不能含换行：${entry%%=*}" >&2; exit 2 ;;
        YUDAO_DATABASE_URL=*|YUDAO_REDIS_URL=*|YUDAO_SERVER_ADDR=*|YUDAO_CAPTCHA_TYPE=*|YUDAO_TEST_*)
          echo "--server-env 不允许覆盖：${entry%%=*}" >&2; exit 2 ;;
        YUDAO_LOG_LEVEL=*)
          echo "--server-env 不接受 YUDAO_LOG_LEVEL，请用 --log-level" >&2; exit 2 ;;
        YUDAO_[A-Z0-9_]*=*) SERVER_ENV+=("$entry") ;;
        *) echo "--server-env 只接受 YUDAO_ 开头的 KEY=VALUE：${entry%%=*}" >&2; exit 2 ;;
      esac
      shift 2 ;;
    --log-level)
      SERVER_LOG_LEVEL="$(printf '%s' "${2:?--log-level 需要参数}" | tr '[:upper:]' '[:lower:]')"
      case "$SERVER_LOG_LEVEL" in
        debug|info|warn|error) ;;
        *) echo "--log-level 只能是 debug、info、warn、error：$2" >&2; exit 2 ;;
      esac
      shift 2 ;;
    --test-pattern)
      TEST_PATTERN="${2:?--test-pattern 需要参数}"
      [[ "$TEST_PATTERN" =~ ^test_[A-Za-z0-9_*]*\.py$ ]] || { echo "--test-pattern 不合法：$TEST_PATTERN" >&2; exit 2; }
      shift 2 ;;
    --file-storage) FILE_STORAGE=1; shift ;;
    --raw-import) RAW_IMPORT=1; shift ;;
    --keep-logs) KEEP_LOGS=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数：$1（见 --help）" >&2; exit 2 ;;
  esac
done

# 强隔离：本轮只使用自己构造的库连接
unset YUDAO_DATABASE_URL YUDAO_REDIS_URL YUDAO_TEST_DATABASE_URL YUDAO_TEST_REDIS_URL

log() { printf '[e2e-go] %s\n' "$*" >&2; }
fail() { log "失败：$*"; exit 1; }

# 固定 Docker context，避免环境变量把命令发到其它节点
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

[[ $RAW_IMPORT -eq 0 || "$DB_KIND" == postgresql ]] || { echo "--raw-import 只用于 --db postgresql" >&2; exit 2; }
if [[ "$DB_KIND" == postgresql ]]; then
  INIT_SQL="$REPO_ROOT/sql/postgresql/ruoyi-vue-pro.sql"
  DB_IMAGE="$POSTGRES_IMAGE"
else
  INIT_SQL="$REPO_ROOT/sql/mysql/ruoyi-vue-pro.sql"
  DB_IMAGE="$MYSQL_IMAGE"
fi
[[ -f "$INIT_SQL" ]] || fail "找不到初始化脚本 $INIT_SQL"
command -v docker >/dev/null || fail "找不到 docker"
command -v python3 >/dev/null || fail "找不到 python3"
command -v openssl >/dev/null || fail "找不到 openssl"
command -v htpasswd >/dev/null || fail "找不到 htpasswd"
docker_cmd version --format '{{.Server.Version}}' >/dev/null 2>&1 \
  || fail "Docker context $DOCKER_CONTEXT_NAME 不可用"

RUN_HEX="$(rand_hex 4)"
RUN_ID="$(date +%Y%m%d%H%M%S)-$RUN_HEX"
RUN_DIR="$E2E_DIR/target/runs/$RUN_ID"
CONTAINER_NAME="yudao-family-e2e-go-$RUN_HEX"
REDIS_CONTAINER_NAME="yudao-family-e2e-go-redis-$RUN_HEX"
RUN_LABEL="yudao-server-family.e2e-run=go-$RUN_ID"
DB_NAME="yudao_e2e_$(rand_hex 4)"
DB_USER="e2e_$(rand_hex 4)"
DB_PASSWORD="$(rand_hex 16)"
REDIS_PASSWORD="$(rand_hex 16)"
CONTAINER_ID=""
REDIS_CONTAINER_ID=""
STORAGE_CONTAINERS=()
SERVER_PIDS=()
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
  else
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
  if [[ $SUCCEEDED -ne 1 && $status -eq 0 ]]; then
    status=1
  fi
  local pid
  for pid in "${SERVER_PIDS[@]+"${SERVER_PIDS[@]}"}"; do
    if kill -0 "$pid" 2>/dev/null; then
      # 服务收到 SIGINT 后优雅退出；5 秒内没退出再强制结束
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
  local name id
  for name in "${STORAGE_CONTAINERS[@]+"${STORAGE_CONTAINERS[@]}"}"; do
    id="$(docker_cmd ps -aq --filter "name=^/${name}$" --filter "label=$RUN_LABEL" 2>/dev/null || true)"
    [[ -n "$id" ]] || continue
    docker_cmd logs "$id" >"$RUN_DIR/${name#yudao-family-e2e-go-}.log" 2>&1 || true
    if docker_cmd rm -f -v "$id" >/dev/null; then
      log "已删除容器 $name"
    else
      log "警告：删除容器 $name 失败，请手动处理"
    fi
  done
  rm -f "$ENV_FILE" "$REDIS_CONF" "$RUN_DIR"/storage-*.env "$RUN_DIR/sftp-users.conf"
  if [[ $status -eq 0 && $KEEP_LOGS -eq 0 ]]; then
    rm -rf "$RUN_DIR"
  else
    log "日志保留在 $RUN_DIR"
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

log "run-id=$RUN_ID docker-context=$DOCKER_CONTEXT_NAME db=$DB_KIND image=$DB_IMAGE redis=$REDIS_IMAGE"

if [[ -z "$SERVER_BIN" ]]; then
  GO_CMD="$(command -v go || true)"
  [[ -n "$GO_CMD" ]] || GO_CMD="/opt/homebrew/bin/go"
  [[ -x "$GO_CMD" ]] || fail "找不到 go，先安装 Go 或传 --server-bin"
  SERVER_BIN="$RUN_DIR/yudao-server"
  log "构建服务：$("$GO_CMD" version)"
  (cd -- "$REPO_ROOT/go" && GOTOOLCHAIN=local GOFLAGS=-mod=readonly "$GO_CMD" build -o "$SERVER_BIN" ./cmd/server) \
    >"$RUN_DIR/build.log" 2>&1 || { cat "$RUN_DIR/build.log" >&2; fail "构建失败"; }
fi
[[ -x "$SERVER_BIN" ]] || fail "找不到服务可执行文件 $SERVER_BIN"
# 用例进程在 e2e/go 下运行（test_app_shutdown.py 自己另起实例），传绝对路径
SERVER_BIN="$(cd -- "$(dirname -- "$SERVER_BIN")" && pwd)/$(basename -- "$SERVER_BIN")"

if [[ "$DB_KIND" == postgresql ]]; then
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

db_query() {
  if [[ "$DB_KIND" == postgresql ]]; then
    (export PGPASSWORD="$DB_PASSWORD"; docker_cmd exec -e PGPASSWORD "$CONTAINER_ID" \
      psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -At -v ON_ERROR_STOP=1 -c "$1")
  else
    (export MYSQL_PWD="$DB_PASSWORD"; docker_cmd exec -e MYSQL_PWD "$CONTAINER_ID" \
      mysql --protocol=TCP -h127.0.0.1 -u"$DB_USER" -N -e "$1" "$DB_NAME")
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
if [[ "$DB_KIND" == postgresql ]]; then
  DB_VERSION="PostgreSQL $(db_query 'SHOW server_version')"
else
  DB_VERSION="MySQL $(db_query 'SELECT VERSION()')"
fi
log "$DB_VERSION 已就绪"
# 按部署步骤执行 go/deploy/postgresql-after-import.sql：原样 PostgreSQL 脚本的 system_tenant_seq 从 167 开始，
# 而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色，不执行时首次经接口新建租户报 1_002_002_001。
# 脚本只前移序列、可重复执行，根 SQL 不改（见 go/AGENTS.md 第 13 节）；此时服务尚未启动，没有其它写入方。
# --raw-import 时不执行，保留原样导入的序列，供 test_tenant_sequence.py 对照（其它建租户的用例会失败）。
if [[ "$DB_KIND" == postgresql ]]; then
  if [[ $RAW_IMPORT -eq 1 ]]; then
    log "--raw-import：不执行 postgresql-after-import.sql，system_tenant_seq 为 $(db_query 'SELECT last_value, is_called FROM system_tenant_seq' | tr '|' ' ')"
  else
    (export PGPASSWORD="$DB_PASSWORD"; docker_cmd exec -i -e PGPASSWORD "$CONTAINER_ID" \
      psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -At -q -v ON_ERROR_STOP=1 -f - \
      < "$REPO_ROOT/go/deploy/postgresql-after-import.sql") >/dev/null || fail "执行 postgresql-after-import.sql 失败"
    log "已执行 postgresql-after-import.sql，system_tenant_seq 为 $(db_query 'SELECT last_value FROM system_tenant_seq')"
  fi
  DATABASE_URL="postgres://$DB_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$DB_NAME"
else
  DATABASE_URL="mysql://$DB_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$DB_NAME"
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

# 社交平台替身（只绑 127.0.0.1 随机端口）：服务经 YUDAO_SOCIAL_API_BASE_OVERRIDE 把平台请求改发到这里，不访问真实平台
SOCIAL_FAKE_PORT_FILE="$RUN_DIR/social-fake.port"
python3 -I -B "$E2E_DIR/social_fake.py" "$SOCIAL_FAKE_PORT_FILE" </dev/null >"$RUN_DIR/social-fake.log" 2>&1 &
SERVER_PIDS+=("$!")
deadline=$((SECONDS + 10))
until [[ -s "$SOCIAL_FAKE_PORT_FILE" ]]; do
  (( SECONDS < deadline )) || fail "社交平台替身在 10 秒内没有就绪"
  sleep 0.2
done
SOCIAL_FAKE_URL="http://127.0.0.1:$(cat "$SOCIAL_FAKE_PORT_FILE")"
log "社交平台替身 $SOCIAL_FAKE_URL"

# 文件存储（--file-storage）：本轮专用的 MinIO、SFTP、FTP 容器，地址与凭据以 E2E_FILE_* 传给用例进程
FILE_STORAGE_ENV=()
# FTP 的控制端口与 5 个连续被动端口：6 个端口同时绑住确认都可用、互不重叠后放开，输出「控制端口 被动起点 被动终点」。
# 在 20000–32767 里随机取：低于 macOS 的临时端口（49152 起）与 Docker 随机映射分到的端口（本机实测在 6 万上下）
ftp_ports() {
  python3 -I - <<'PY'
import random
import socket

for _ in range(200):
    control, start = random.randrange(20000, 32768), random.randrange(20000, 32768 - 4)
    ports = [control, *range(start, start + 5)]
    if control in ports[1:]:
        continue
    held = []
    try:
        for port in ports:
            held.append(socket.socket())
            held[-1].bind(("127.0.0.1", port))
    except OSError:
        continue
    finally:
        for sock in held:
            sock.close()
    print(control, start, start + 4)
    break
else:
    raise SystemExit("200 次都没有找到可用的端口组合")
PY
}
mapped_port() { docker_cmd port "$1" "$2" | sed -n 's/^127\.0\.0\.1://p' | head -n 1; }
# 用法：storage_run <名称后缀> <docker run 的其余参数>；设置 STARTED_NAME。名称与标签都按本轮唯一，结束时由 cleanup
# 删除（先登记再创建，docker run 中途失败也能清理；不能在子 shell 里调用）
storage_run() {
  STARTED_NAME="yudao-family-e2e-go-$1-$RUN_HEX"
  shift
  STORAGE_CONTAINERS+=("$STARTED_NAME")
  docker_cmd run -d --name "$STARTED_NAME" --label "$RUN_LABEL" "$@" >/dev/null
}
wait_tcp() {
  python3 -I - "$1" <<'PY'
import socket
import sys
socket.create_connection(("127.0.0.1", int(sys.argv[1])), 2).close()
PY
}
start_file_storage() {
  local minio_user minio_pass sftp_pass ftp_pass minio sftp minio_port sftp_port ftp_port pasv_min pasv_max port
  minio_user="ak$(rand_hex 4)"; minio_pass="$(rand_hex 16)"; sftp_pass="$(rand_hex 12)"; ftp_pass="$(rand_hex 12)"
  (
    umask 077
    # MINIO_DOMAIN=localhost：bucket.localhost 解析到本机，虚拟主机风格可用
    printf 'MINIO_ROOT_USER=%s\nMINIO_ROOT_PASSWORD=%s\nMINIO_DOMAIN=localhost\n' "$minio_user" "$minio_pass" \
      >"$RUN_DIR/storage-minio.env"
    printf 'sftpuser:%s:::upload\n' "$sftp_pass" >"$RUN_DIR/sftp-users.conf"
  )
  chmod 644 "$RUN_DIR/sftp-users.conf"
  storage_run minio --env-file "$RUN_DIR/storage-minio.env" -p 127.0.0.1::9000 "$MINIO_IMAGE" server /data
  minio=$STARTED_NAME
  # SFTP：用户 sftpuser，chroot 后可写目录是 /upload（宿主上的 /home/sftpuser/upload）
  storage_run sftp -v "$RUN_DIR/sftp-users.conf:/etc/sftp/users.conf:ro" -p 127.0.0.1::22 "$SFTP_IMAGE"
  sftp=$STARTED_NAME
  # FTP：被动端口与宿主同号映射，ADDRESS=127.0.0.1。端口选好到 docker 绑定之间仍可能被别的进程占用：docker run 在
  # 绑定阶段失败（address already in use、port is already allocated）时删除这次建出的容器，换一组端口重试；
  # 其它启动错误与重试用尽都直接失败，日志写明是夹具端口分配失败，用例还没开始
  local ftp attempt ports ftp_id ftp_err="$RUN_DIR/ftp-run.err"
  ftp="yudao-family-e2e-go-ftp-$RUN_HEX"
  STORAGE_CONTAINERS+=("$ftp")
  for attempt in 1 2 3 4 5; do
    ports="$(ftp_ports)" || fail "FTP 夹具端口分配失败：找不到互不重叠且都可用的控制端口与 5 个连续被动端口"
    read -r ftp_port pasv_min pasv_max <<<"$ports"
    (
      umask 077
      printf 'USERS=ftpuser|%s\nADDRESS=127.0.0.1\nMIN_PORT=%s\nMAX_PORT=%s\n' "$ftp_pass" "$pasv_min" "$pasv_max" \
        >"$RUN_DIR/storage-ftp.env"
    )
    if docker_cmd run -d --name "$ftp" --label "$RUN_LABEL" --env-file "$RUN_DIR/storage-ftp.env" \
      -p "127.0.0.1:$ftp_port:21" -p "127.0.0.1:$pasv_min-$pasv_max:$pasv_min-$pasv_max" "$FTP_IMAGE" \
      >/dev/null 2>"$ftp_err"; then
      break
    fi
    if ! grep -qE 'address already in use|port is already allocated' "$ftp_err"; then
      cat "$ftp_err" >&2
      fail "FTP 容器启动失败（不是端口冲突）"
    fi
    ftp_id="$(docker_cmd ps -aq --filter "name=^/${ftp}$" --filter "label=$RUN_LABEL")"
    [[ -z "$ftp_id" ]] || docker_cmd rm -f -v "$ftp_id" >/dev/null
    log "FTP 端口 ${ftp_port}、${pasv_min}-${pasv_max} 绑定冲突（第 ${attempt} 次），已删除该次容器：$(tail -n 1 "$ftp_err")"
    (( attempt < 5 )) || fail "FTP 夹具端口分配失败：连续 5 次端口绑定冲突，用例未开始"
  done
  minio_port="$(mapped_port "$minio" 9000/tcp)"; sftp_port="$(mapped_port "$sftp" 22/tcp)"
  [[ -n "$minio_port" && -n "$sftp_port" ]] || fail "取不到文件存储容器的映射端口"
  local deadline=$((SECONDS + 90))
  until [[ "$(http_status "http://127.0.0.1:$minio_port/minio/health/live")" == "200" ]]; do
    (( SECONDS < deadline )) || fail "MinIO 在 90 秒内没有就绪"
    sleep 1
  done
  for port in "$sftp_port" "$ftp_port"; do
    until wait_tcp "$port" 2>/dev/null; do
      (( SECONDS < deadline )) || fail "文件存储端口 $port 在 90 秒内没有就绪"
      sleep 1
    done
  done
  # 端口可连后 sshd、vsftpd 还要几秒完成初始化（生成主机密钥、建用户）
  sleep 3
  FILE_STORAGE_ENV=(
    E2E_FILE_S3_ENDPOINT="http://127.0.0.1:$minio_port" E2E_FILE_S3_VHOST_ENDPOINT="http://localhost:$minio_port"
    E2E_FILE_S3_ACCESS_KEY="$minio_user" E2E_FILE_S3_SECRET_KEY="$minio_pass"
    E2E_FILE_SFTP_HOST=127.0.0.1 E2E_FILE_SFTP_PORT="$sftp_port" E2E_FILE_SFTP_USER=sftpuser
    E2E_FILE_SFTP_PASSWORD="$sftp_pass" E2E_FILE_SFTP_BASE_PATH=/upload
    E2E_FILE_SFTP_CONTAINER="$sftp" E2E_FILE_SFTP_CONTAINER_ROOT=/home/sftpuser
    E2E_FILE_FTP_HOST=127.0.0.1 E2E_FILE_FTP_PORT="$ftp_port" E2E_FILE_FTP_USER=ftpuser
    E2E_FILE_FTP_PASSWORD="$ftp_pass" E2E_FILE_FTP_BASE_PATH=/ftp/ftpuser/e2e-abs E2E_FILE_FTP_RELATIVE_BASE_PATH=e2e-rel
  )
  log "文件存储容器已就绪：MinIO 127.0.0.1:${minio_port}，SFTP 127.0.0.1:${sftp_port}，FTP 127.0.0.1:${ftp_port}（被动 ${pasv_min}-${pasv_max}）"
}
if [[ $FILE_STORAGE -eq 1 ]]; then
  log "文件存储镜像：${MINIO_IMAGE}、${SFTP_IMAGE}、${FTP_IMAGE}"
  start_file_storage
fi

# 白名单环境：调用方的其它变量（YUDAO_*、代理等）不传给服务。
# 用法：start_server <验证码类型> <日志文件>；设置 STARTED_PID
start_server() {
  # 先建好日志文件：后台进程的重定向可能晚于 wait_server 第一次读取，set -e 下 sed 读不到文件会让脚本退出
  : >"$2"
  env -i \
    PATH="/usr/bin:/bin:/usr/sbin:/sbin" HOME="$RUN_DIR" LANG="${LANG:-C.UTF-8}" \
    YUDAO_DATABASE_URL="$DATABASE_URL" \
    YUDAO_REDIS_URL="redis://:$REDIS_PASSWORD@127.0.0.1:$REDIS_PORT/0" \
    YUDAO_SERVER_ADDR="127.0.0.1:0" \
    YUDAO_LOG_LEVEL="$SERVER_LOG_LEVEL" \
    YUDAO_SOCIAL_API_BASE_OVERRIDE="$SOCIAL_FAKE_URL" \
    "${SERVER_ENV[@]+"${SERVER_ENV[@]}"}" \
    YUDAO_CAPTCHA_TYPE="$1" \
    "$SERVER_BIN" </dev/null >"$2" 2>&1 &
  STARTED_PID=$!
  SERVER_PIDS+=("$STARTED_PID")
}

# 用法：wait_server <pid> <日志文件>；就绪后设置 READY_URL
wait_server() {
  local pid=$1 server_log=$2 app_addr
  local deadline=$((SECONDS + SERVER_TIMEOUT_SECONDS))
  READY_URL=""
  until [[ -n "$READY_URL" && "$(http_status "$READY_URL/admin-api/system/tenant/get-id-by-name?name=")" == "200" ]]; do
    if [[ -z "$READY_URL" ]]; then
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

start_server blockPuzzle "$RUN_DIR/server-block-puzzle.log"
wait_server "$STARTED_PID" "$RUN_DIR/server-block-puzzle.log"
BASE_URL=$READY_URL
start_server clickWord "$RUN_DIR/server-click-word.log"
wait_server "$STARTED_PID" "$RUN_DIR/server-click-word.log"
BASE_URL_CLICK_WORD=$READY_URL
start_server pictureWord "$RUN_DIR/server-picture-word.log"
wait_server "$STARTED_PID" "$RUN_DIR/server-picture-word.log"
BASE_URL_PICTURE_WORD=$READY_URL
log "三个服务实例已就绪，开始运行用例"

# --server-env 按行传给用例（值可含空格，参数解析时已拒绝换行）
SERVER_ENV_LINES=""
if [[ ${#SERVER_ENV[@]} -gt 0 ]]; then
  SERVER_ENV_LINES="$(printf '%s\n' "${SERVER_ENV[@]}")"
fi

# 用例进程同样只拿白名单环境：PATH（docker、openssl、htpasswd）、HOME（docker context 配置）与 E2E_*
set +e
(
  cd -- "$E2E_DIR"
  env -i PATH="$PATH" HOME="$HOME" LANG="${LANG:-C.UTF-8}" \
    E2E_BASE_URL="$BASE_URL" \
    E2E_BASE_URL_CLICK_WORD="$BASE_URL_CLICK_WORD" \
    E2E_BASE_URL_PICTURE_WORD="$BASE_URL_PICTURE_WORD" \
    E2E_DOCKER_CONTEXT="$DOCKER_CONTEXT_NAME" \
    E2E_DB_KIND="$DB_KIND" \
    E2E_DB_CONTAINER="$CONTAINER_ID" \
    E2E_DB_NAME="$DB_NAME" \
    E2E_DB_PORT="$DB_PORT" \
    E2E_DB_USER="$DB_USER" \
    E2E_DB_PASSWORD="$DB_PASSWORD" \
    E2E_REDIS_CONTAINER="$REDIS_CONTAINER_ID" \
    E2E_REDIS_PASSWORD="$REDIS_PASSWORD" \
    E2E_SOCIAL_FAKE_URL="$SOCIAL_FAKE_URL" \
    E2E_SERVER_ENV="$SERVER_ENV_LINES" \
    E2E_SERVER_ENV_COUNT="${#SERVER_ENV[@]}" \
    E2E_SERVER_BIN="$SERVER_BIN" \
    E2E_SERVER_DATABASE_URL="$DATABASE_URL" \
    E2E_SERVER_REDIS_URL="redis://:$REDIS_PASSWORD@127.0.0.1:$REDIS_PORT/0" \
    E2E_RUN_DIR="$RUN_DIR" \
    E2E_RAW_IMPORT="$RAW_IMPORT" \
    "${FILE_STORAGE_ENV[@]+"${FILE_STORAGE_ENV[@]}"}" \
    python3 -I -B -m unittest discover -s "$E2E_DIR" -p "$TEST_PATTERN" -v
) 2>&1 | tee "$RUN_DIR/unittest.log" >&2
TEST_STATUS=${PIPESTATUS[0]}
set -e
[[ $TEST_STATUS -eq 0 ]] || fail "用例未全部通过（见 $RUN_DIR/unittest.log）"

# 日志级别生效：除固定输出的「开始监听」一行外，三个实例的日志里没有低于所选级别的记录
case "$SERVER_LOG_LEVEL" in
  info) BLOCKED_LEVELS='level=DEBUG' ;;
  warn) BLOCKED_LEVELS='level=(DEBUG|INFO)' ;;
  error) BLOCKED_LEVELS='level=(DEBUG|INFO|WARN)' ;;
  *) BLOCKED_LEVELS='' ;;
esac
if [[ -n "$BLOCKED_LEVELS" ]]; then
  for server_log in "$RUN_DIR"/server-*.log; do
    if grep -E "$BLOCKED_LEVELS" "$server_log" | grep -v '开始监听' >/dev/null; then
      fail "日志级别 $SERVER_LOG_LEVEL 未生效：$server_log 有更低级别的记录"
    fi
  done
  log "日志级别 $SERVER_LOG_LEVEL 已生效（三个实例的日志里没有更低级别的记录）"
fi
SUCCEEDED=1
log "全部用例通过（${DB_VERSION}，Redis ${REDIS_VERSION}）"
