#!/usr/bin/env bash
# .NET 服务的 HTTP E2E 入口。用法见 --help。
set -euo pipefail

usage() {
  cat <<'EOF'
用法：e2e/dotnet/run.sh [选项]

运行 .NET 服务的 HTTP E2E（当前只有 HTTP 用例，没有浏览器用例）。每次运行：
  1. 用 dotnet/.dotnet 里锁定版本的 SDK（dotnet/scripts/dotnet.sh）以 Release、锁文件模式发布
     dotnet/src/Server/Yudao.Server.csproj，产物放在本轮日志目录；传 --server-dll 时直接使用该文件、不发布；
  2. 在指定的 Docker context 新建专用的数据库（MySQL 或 PostgreSQL，见 --db）与 Redis 容器（dotnet/scripts/testdb.sh），
     只绑定 127.0.0.1 的随机端口，库名、账号、密码随机生成，用仓库根 sql/mysql/ruoyi-vue-pro.sql 或
     sql/postgresql/ruoyi-vue-pro.sql（只读挂载）初始化；PostgreSQL 导入后执行 dotnet/scripts/postgresql-after-import.sql
     （把 system_tenant_seq 推过已用的最大租户编号，访问令牌序列推过两张令牌表的最大编号）；
  3. 启动社交平台替身（social_fake.py，只绑 127.0.0.1 随机端口）；用白名单环境（env -i，只传 PATH、HOME、LANG、
     本脚本构造的连接串、指向替身的 YUDAO_SOCIAL_API_BASE_OVERRIDE 和 --server-env）在同一份库与 Redis
     上启动三个服务实例，验证码类型分别为 blockPuzzle（主实例）、clickWord、pictureWord；均监听
     127.0.0.1:0，脚本从服务日志的「开始监听」一行读出实际地址；不读取、不传递调用方的 YUDAO_* 变量；
  4. 用 Python 标准库运行 e2e/tests 和 e2e/dotnet 的用例，只通过 HTTP 访问服务，测试数据由用例现场写入；
  5. 无论成功失败，停止本轮启动的服务，删除本轮创建的两个容器及其匿名卷（按本轮唯一名称与标签查找）。

选项：
  --server-dll PATH       已发布的 Yudao.Server.dll；不传时现场发布
  --docker-context NAME   Docker context，默认 desktop-linux；忽略 DOCKER_HOST、DOCKER_CONTEXT
  --db KIND               数据库：mysql（默认）或 postgresql；用例里按 MySQL 写的 SQL 由 e2e_support.run_sql 改写
  --mysql-image IMAGE     MySQL 镜像，默认 mysql:8.4
  --postgres-image IMAGE  PostgreSQL 镜像，默认 postgres:17-alpine
  --redis-image IMAGE     Redis 镜像，默认 redis:7-alpine
  --file-storage          启动本轮独立的 MinIO、FTP、SFTP 服务
  --server-env KEY=VALUE  追加给三个服务实例的环境变量（只允许 YUDAO_ 开头的非连接串配置，
                          不能覆盖 YUDAO_CAPTCHA_TYPE、YUDAO_LOG_LEVEL），可重复；值不能含换行。
                          例如 --server-env YUDAO_CAPTCHA_ENABLE=false 时用例按关闭验证码断言
  --log-level LEVEL       服务日志级别 debug/info/warn/error（不区分大小写），默认 info；
                          「开始监听」一行固定输出，任何级别都能发现随机端口
  --keep-logs             成功时也保留本轮日志（失败时总是保留）
  -h, --help              显示本说明

依赖：bash、docker、python3（3.9 及以上）、openssl、htpasswd；dotnet/.dotnet 下已安装 SDK
  （dotnet/scripts/install-sdk.sh），发布时使用 dotnet/.nuget 的包缓存。
超时：数据库初始化 240 秒，服务启动 60 秒，超时即失败。
日志：e2e/dotnet/target/runs/<run-id>/（publish.log、server-block-puzzle.log、server-click-word.log、
  server-picture-word.log、social-fake.log、unittest.log 与两个容器的日志）。
EOF
}

E2E_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$E2E_DIR/../.." && pwd)"
DOTNET_DIR="$REPO_ROOT/dotnet"
SERVER_DLL=""
FILE_STORAGE=0
SERVER_ENV=()
SERVER_LOG_LEVEL="info"
KEEP_LOGS=0
SERVER_TIMEOUT_SECONDS=60
TESTDB_DOCKER_CONTEXT="desktop-linux"
TESTDB_DB_KIND="mysql"
TESTDB_MYSQL_IMAGE="mysql:8.4"
TESTDB_POSTGRES_IMAGE="postgres:17-alpine"
TESTDB_REDIS_IMAGE="redis:7-alpine"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --server-dll) SERVER_DLL="${2:?--server-dll 需要参数}"; shift 2 ;;
    --docker-context) TESTDB_DOCKER_CONTEXT="${2:?--docker-context 需要参数}"; shift 2 ;;
    --db)
      TESTDB_DB_KIND="${2:?--db 需要参数}"
      [[ "$TESTDB_DB_KIND" == mysql || "$TESTDB_DB_KIND" == postgresql ]] || { echo "--db 只能是 mysql 或 postgresql" >&2; exit 2; }
      shift 2 ;;
    --mysql-image) TESTDB_MYSQL_IMAGE="${2:?--mysql-image 需要参数}"; shift 2 ;;
    --postgres-image) TESTDB_POSTGRES_IMAGE="${2:?--postgres-image 需要参数}"; shift 2 ;;
    --redis-image) TESTDB_REDIS_IMAGE="${2:?--redis-image 需要参数}"; shift 2 ;;
    --file-storage) FILE_STORAGE=1; shift ;;
    --server-env)
      entry="${2:?--server-env 需要参数}"
      case "$entry" in
        *$'\n'*|*$'\r'*)
          echo "--server-env 的值不能含换行：${entry%%=*}" >&2; exit 2 ;;
        YUDAO_DATABASE_URL=*|YUDAO_REDIS_URL=*|YUDAO_SERVER_ADDR=*|YUDAO_CAPTCHA_TYPE=*|YUDAO_SOCIAL_API_BASE_OVERRIDE=*|YUDAO_IT_*|YUDAO_TEST_*)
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
    --keep-logs) KEEP_LOGS=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数：$1（见 --help）" >&2; exit 2 ;;
  esac
done

# 强隔离：本轮只使用自己构造的库连接
unset YUDAO_DATABASE_URL YUDAO_REDIS_URL YUDAO_IT_DATABASE_URL YUDAO_IT_REDIS_URL

log() { printf '[e2e-dotnet] %s\n' "$*" >&2; }
fail() { log "失败：$*"; exit 1; }

# testdb.sh 读取上面的 TESTDB_* 选项；它的 docker 调用固定 context 并忽略 DOCKER_HOST 等变量
# shellcheck source=../../dotnet/scripts/testdb.sh
source "$DOTNET_DIR/scripts/testdb.sh"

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

command -v docker >/dev/null || fail "找不到 docker"
command -v python3 >/dev/null || fail "找不到 python3"
command -v openssl >/dev/null || fail "找不到 openssl"
command -v htpasswd >/dev/null || fail "找不到 htpasswd"
[[ -x "$DOTNET_DIR/.dotnet/dotnet" ]] || fail "缺少 dotnet/.dotnet 下的 SDK，先运行 dotnet/scripts/install-sdk.sh"

RUN_ID="$(date +%Y%m%d%H%M%S)-$(testdb_rand_hex 4)"
RUN_DIR="$E2E_DIR/target/runs/$RUN_ID"
SERVER_PIDS=()
SUCCEEDED=0
mkdir -p "$RUN_DIR"
chmod 700 "$RUN_DIR"

RUN_HEX="${RUN_ID##*-}"
RUN_LABEL="yudao-server-family.e2e-run=dotnet-$RUN_ID"
rand_hex() { testdb_rand_hex "$@"; }
docker_cmd() { testdb_docker "$@"; }

cleanup() {
  local status=$?
  trap - EXIT INT TERM
  cleanup_storage
  if [[ $SUCCEEDED -ne 1 && $status -eq 0 ]]; then
    status=1
  fi
  local pid
  for pid in "${SERVER_PIDS[@]+"${SERVER_PIDS[@]}"}"; do
    if kill -0 "$pid" 2>/dev/null; then
      # SIGTERM 触发 ASP.NET Core 的优雅停机；5 秒内没退出再强制结束
      kill -TERM "$pid" 2>/dev/null || true
      for _ in 1 2 3 4 5 6 7 8 9 10; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.5
      done
      kill -9 "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
      log "已停止服务 pid=$pid"
    fi
  done
  testdb_stop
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

if [[ "$TESTDB_DB_KIND" == postgresql ]]; then
  log "run-id=$RUN_ID docker-context=$TESTDB_DOCKER_CONTEXT postgresql=$TESTDB_POSTGRES_IMAGE redis=$TESTDB_REDIS_IMAGE"
else
  log "run-id=$RUN_ID docker-context=$TESTDB_DOCKER_CONTEXT mysql=$TESTDB_MYSQL_IMAGE redis=$TESTDB_REDIS_IMAGE"
fi

if [[ -z "$SERVER_DLL" ]]; then
  log "发布服务：SDK $("$DOTNET_DIR/scripts/dotnet.sh" --version)"
  "$DOTNET_DIR/scripts/dotnet.sh" publish "$DOTNET_DIR/src/Server/Yudao.Server.csproj" -c Release \
    -p:RestoreLockedMode=true -o "$RUN_DIR/publish" -nologo >"$RUN_DIR/publish.log" 2>&1 \
    || { tail -n 40 "$RUN_DIR/publish.log" >&2; fail "发布失败"; }
  SERVER_DLL="$RUN_DIR/publish/Yudao.Server.dll"
fi
[[ -f "$SERVER_DLL" ]] || fail "找不到服务程序集 $SERVER_DLL"

testdb_start "$RUN_DIR" dotnet-e2e || fail "专用数据库（${TESTDB_DB_KIND}）、Redis 没有就绪"

# 社交平台替身（只绑 127.0.0.1 随机端口）：服务经 YUDAO_SOCIAL_API_BASE_OVERRIDE 把平台请求改发到这里，不访问真实平台
SOCIAL_FAKE_PORT_FILE="$RUN_DIR/social-fake.port"
python3 -I -B "$REPO_ROOT/e2e/support/social_fake.py" "$SOCIAL_FAKE_PORT_FILE" </dev/null >"$RUN_DIR/social-fake.log" 2>&1 &
SERVER_PIDS+=("$!")
deadline=$((SECONDS + 10))
until [[ -s "$SOCIAL_FAKE_PORT_FILE" ]]; do
  (( SECONDS < deadline )) || fail "社交平台替身在 10 秒内没有就绪"
  sleep 0.2
done
SOCIAL_FAKE_URL="http://127.0.0.1:$(cat "$SOCIAL_FAKE_PORT_FILE")"
log "社交平台替身 $SOCIAL_FAKE_URL"

# 白名单环境：调用方的其它变量（YUDAO_*、代理等）不传给服务。
# 用法：start_server <验证码类型> <日志文件>；设置 STARTED_PID
start_server() {
  # 先在本进程建好日志文件：重定向在后台子进程里才执行，负载高时 wait_server 的 sed 可能先读到不存在的文件而让脚本退出
  : >"$2"
  env -i \
    PATH="/usr/bin:/bin:/usr/sbin:/sbin" HOME="$RUN_DIR" LANG="${LANG:-C.UTF-8}" \
    YUDAO_DATABASE_URL="$TESTDB_DATABASE_URL" \
    YUDAO_REDIS_URL="$TESTDB_REDIS_URL" \
    YUDAO_SERVER_ADDR="127.0.0.1:0" \
    YUDAO_LOG_LEVEL="$SERVER_LOG_LEVEL" \
    YUDAO_SOCIAL_API_BASE_OVERRIDE="$SOCIAL_FAKE_URL" \
    "${SERVER_ENV[@]+"${SERVER_ENV[@]}"}" \
    YUDAO_CAPTCHA_TYPE="$1" \
    "$DOTNET_DIR/scripts/dotnet.sh" "$SERVER_DLL" </dev/null >"$2" 2>&1 &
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
      app_addr="$(sed -n 's/.*"Message":"开始监听","addr":"\(127\.0\.0\.1:[0-9][0-9]*\)".*/\1/p' "$server_log" | head -n 1)"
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
    E2E_BASE_URL_2="$BASE_URL_CLICK_WORD" \
    E2E_BASE_URL_CLICK_WORD="$BASE_URL_CLICK_WORD" \
    E2E_BASE_URL_PICTURE_WORD="$BASE_URL_PICTURE_WORD" \
    E2E_DOCKER_CONTEXT="$TESTDB_DOCKER_CONTEXT" \
    E2E_DB_KIND="$TESTDB_DB_KIND" \
    E2E_DB_CONTAINER="$TESTDB_DB_CONTAINER_ID" \
    E2E_DB_NAME="$TESTDB_DB_NAME" \
    E2E_DB_PORT="$TESTDB_DB_PORT" \
    E2E_DB_USER="$TESTDB_DB_USER" \
    E2E_DB_PASSWORD="$TESTDB_DB_PASSWORD" \
    E2E_REDIS_CONTAINER="$TESTDB_REDIS_CONTAINER_ID" \
    E2E_REDIS_PASSWORD="$TESTDB_REDIS_PASSWORD" \
    E2E_SERVER_ENV="$SERVER_ENV_LINES" \
    E2E_SOCIAL_FAKE_URL="$SOCIAL_FAKE_URL" \
    "${FILE_STORAGE_ENV[@]+"${FILE_STORAGE_ENV[@]}"}" \
    E2E_NATIVE="${E2E_NATIVE:-}" E2E_ONLY="${E2E_ONLY:-}" python3 -I -B "$REPO_ROOT/e2e/run_tests.py" dotnet
) 2>&1 | tee "$RUN_DIR/unittest.log" >&2
TEST_STATUS=${PIPESTATUS[0]}
set -e
[[ $TEST_STATUS -eq 0 ]] || fail "用例未全部通过（见 $RUN_DIR/unittest.log）"

# 日志级别生效：除固定输出的「开始监听」一行外，三个实例的日志里没有低于所选级别的记录
case "$SERVER_LOG_LEVEL" in
  info) BLOCKED_LEVELS='"LogLevel":"(Trace|Debug)"' ;;
  warn) BLOCKED_LEVELS='"LogLevel":"(Trace|Debug|Information)"' ;;
  error) BLOCKED_LEVELS='"LogLevel":"(Trace|Debug|Information|Warning)"' ;;
  *) BLOCKED_LEVELS='' ;;
esac
if [[ -n "$BLOCKED_LEVELS" ]]; then
  for server_log in "$RUN_DIR"/server-*.log; do
    if grep -E "$BLOCKED_LEVELS" "$server_log" | grep -v '"Message":"开始监听"' >/dev/null; then
      fail "日志级别 $SERVER_LOG_LEVEL 未生效：$server_log 有更低级别的记录"
    fi
  done
  log "日志级别 $SERVER_LOG_LEVEL 已生效（三个实例的日志里没有更低级别的记录）"
fi
SUCCEEDED=1
log "全部用例通过（${TESTDB_DB_VERSION}，Redis ${TESTDB_REDIS_VERSION}）"
