#!/usr/bin/env bash
# Python 服务的真库集成与 HTTP E2E 入口。用法见 --help。
set -euo pipefail

usage() {
  cat <<'EOF'
用法：e2e/python/run.sh [选项]

在本轮专用的数据库（MySQL、MariaDB、TiDB、PostgreSQL、Oracle、金仓或 SQL Server）与 Redis 上运行 Python 服务的测试（当前没有浏览器用例）。每次运行：
  1. 在 python/ 下 uv sync --frozen（SQL Server 额外启用 sqlserver，可选依赖以 uv.lock 为准，虚拟环境 python/.venv）；
  2. 在指定的 Docker context 新建专用的数据库与 Redis 容器，只绑定 127.0.0.1 的随机端口，
     库名、账号、密码随机生成，用仓库根 sql/ 中对应的 ruoyi-vue-pro.sql
     原样初始化；PostgreSQL 和金仓导入后按部署步骤执行 python/deploy/postgresql-after-import.sql，SQL Server 导入后执行
     python/deploy/sqlserver-after-import.sql，
     把 system_tenant_seq 推过已用的最大租户编号（原样脚本从 167 开始，与种子角色的租户编号重叠；只前移、可重复执行，
     见 python/AGENTS.md 第 13 节）；
  3. 按 --suite 运行：
     integration：在 python/ 下运行 pytest -m integration（进程内 ASGI 调用 + 真库），只传本轮连接串；
       --db postgresql、kingbase、highgo 或 opengauss 时只运行同时标了 postgresql 的用例（pytest -m "integration and postgresql"）；
     e2e：用白名单环境（env -i，只传 PATH、HOME、LANG、本脚本构造的连接串和 --server-env）启动三个服务实例，
       验证码类型分别为 blockPuzzle（主实例）、clickWord、pictureWord，均监听 127.0.0.1:0，脚本从服务的 JSON
       日志「开始监听」一行读出实际地址；再用 Python 标准库运行 e2e/tests 和 e2e/python 的用例，只经 HTTP 访问服务；
     all：先 integration 再 e2e（同一套容器）；
  4. 无论成功失败，停止本轮启动的服务，删除本轮创建的两个容器及其匿名卷（按本轮唯一名称与标签查找）。
  不读取、不传递调用方的 YUDAO_* 变量。

选项：
  --suite NAME            integration、e2e 或 all，默认 e2e
  --db KIND               数据库：mysql（默认）、mariadb、tidb、oceanbase、postgresql、oracle、polardb、kingbase、highgo、
                          opengauss、mogdb、gaussdb、vastbase 或 sqlserver（PostgreSQL 系的 integration 只跑标了 postgresql 的用例）
  --pattern GLOB          只运行匹配的 HTTP 用例文件，默认 test_*.py
  --docker-context NAME   Docker context，默认 desktop-linux；忽略 DOCKER_HOST、DOCKER_CONTEXT
  --mysql-image IMAGE     MySQL 镜像，默认 mysql:8.4、mariadb:11.4 或 pingcap/tidb:v8.5.8
  --kingbase-image IMAGE  金仓 PG 模式镜像，默认按 Docker 架构选本地 V009R001C001B0025
  --postgres-image IMAGE  PostgreSQL 镜像，默认 postgres:17-alpine
  --oracle-image IMAGE    Oracle 镜像，默认 gvenzl/oracle-free:23.7-slim-faststart（服务 FREEPDB1）
  --redis-image IMAGE     Redis 镜像，默认 redis:7-alpine
  --file-storage          启动本轮独立的 MinIO、FTP、SFTP 服务
  --server-env KEY=VALUE  追加给三个服务实例的环境变量（只允许 YUDAO_ 开头的非连接串配置，
                          不能覆盖 YUDAO_CAPTCHA_TYPE、YUDAO_LOG_LEVEL），可重复；值可以含空格，
                          不能含换行。例如 --server-env YUDAO_CAPTCHA_ENABLE=false 时用例按关闭验证码断言；
                          integration 套件只采用其中的 YUDAO_CAPTCHA_ENABLE
  --log-level LEVEL       服务日志级别 debug/info/warn/error（不区分大小写），默认 info；
                          服务的「开始监听」一行固定输出，任何级别都能发现随机端口
  --raw-import            只用于 --suite e2e --db postgresql、kingbase、highgo 或 opengauss：导入后不执行 postgresql-after-import.sql，序列保持原样导入的状态，
                          用例进程收到 E2E_RAW_IMPORT=1；配合 --pattern test_tenant_sequence.py 做原样导入对照
                          （其它经接口建租户的用例在原样序列上会报 1_002_002_001）
  --keep-logs             成功时也保留本轮日志（失败时总是保留）
  --server-timeout SEC    每个服务实例、社交平台替身从启动到就绪的时限（正整数秒），默认 30；本机磁盘繁忙时
                          导入模块可能超过 30 秒
  -h, --help              显示本说明

依赖：bash、docker、uv、python3（3.9 及以上，运行 HTTP 用例）、openssl、htpasswd。
超时：数据库初始化 180 秒，服务启动默认 30 秒（--server-timeout），超时即失败。
日志：e2e/python/target/runs/<run-id>/（uv-sync.log、pytest.log、server-block-puzzle.log、
  server-click-word.log、server-picture-word.log、unittest.log、db.log、redis.log；PostgreSQL 另有
  after-import.log，即部署脚本的 NOTICE 核对行）。
EOF
}

E2E_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$E2E_DIR/../.." && pwd)"
PY_DIR="$REPO_ROOT/python"
SUITE="e2e"
DB_KIND="mysql"
TEST_PATTERN="test_*.py"
DOCKER_CONTEXT_NAME="desktop-linux"
MYSQL_IMAGE=""
KINGBASE_IMAGE=""
POSTGRES_IMAGE="postgres:17-alpine"
ORACLE_IMAGE="gvenzl/oracle-free:23.7-slim-faststart"
REDIS_IMAGE="redis:7-alpine"
FILE_STORAGE=0
SERVER_ENV=()
SERVER_LOG_LEVEL="info"
KEEP_LOGS=0
RAW_IMPORT=0
DB_TIMEOUT_SECONDS=180
SERVER_TIMEOUT_SECONDS=30

while [[ $# -gt 0 ]]; do
  case "$1" in
    --suite)
      SUITE="${2:?--suite 需要参数}"
      case "$SUITE" in
        integration|e2e|all) ;;
        *) echo "--suite 只能是 integration、e2e、all：$SUITE" >&2; exit 2 ;;
      esac
      shift 2 ;;
    --db)
      DB_KIND="${2:?--db 需要参数}"
      [[ "$DB_KIND" =~ ^(mysql|mariadb|tidb|oceanbase|postgresql|oracle|polardb|kingbase|highgo|opengauss|mogdb|gaussdb|vastbase|sqlserver)$ ]] || { echo "--db 不支持 ${DB_KIND}（见 --help）" >&2; exit 2; }
      shift 2 ;;
    --pattern)
      TEST_PATTERN="${2:?--pattern 需要参数}"
      [[ "$TEST_PATTERN" == test_*.py && "$TEST_PATTERN" != */* ]] \
        || { echo "--pattern 须形如 test_*.py，不含路径" >&2; exit 2; }
      shift 2 ;;
    --docker-context) DOCKER_CONTEXT_NAME="${2:?--docker-context 需要参数}"; shift 2 ;;
    --mysql-image) MYSQL_IMAGE="${2:?--mysql-image 需要参数}"; shift 2 ;;
    --kingbase-image) KINGBASE_IMAGE="${2:?--kingbase-image 需要参数}"; shift 2 ;;
    --postgres-image) POSTGRES_IMAGE="${2:?--postgres-image 需要参数}"; shift 2 ;;
    --oracle-image) ORACLE_IMAGE="${2:?--oracle-image 需要参数}"; shift 2 ;;
    --redis-image) REDIS_IMAGE="${2:?--redis-image 需要参数}"; shift 2 ;;
    --file-storage) FILE_STORAGE=1; shift ;;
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
    --keep-logs) KEEP_LOGS=1; shift ;;
    --raw-import) RAW_IMPORT=1; shift ;;
    --server-timeout)
      SERVER_TIMEOUT_SECONDS="${2:?--server-timeout 需要参数}"
      [[ "$SERVER_TIMEOUT_SECONDS" =~ ^[1-9][0-9]{0,3}$ ]] \
        || { echo "--server-timeout 须为 1–9999 的整数秒：$SERVER_TIMEOUT_SECONDS" >&2; exit 2; }
      shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数：$1（见 --help）" >&2; exit 2 ;;
  esac
done
if [[ $RAW_IMPORT -eq 1 && ( ! "$DB_KIND" =~ ^(postgresql|kingbase|highgo|opengauss)$ || "$SUITE" != e2e ) ]]; then
  echo "--raw-import 只用于 --suite e2e --db postgresql、kingbase、highgo 或 opengauss，集成测试会改动序列" >&2
  exit 2
fi

# 真库集成测试大多按 MySQL 写；PostgreSQL 只跑两种库通用、标了 postgresql 的用例
PYTEST_MARK="integration"
[[ "$DB_KIND" =~ ^(postgresql|polardb|kingbase|highgo|opengauss|mogdb|gaussdb|vastbase)$ ]] && PYTEST_MARK="integration and postgresql"

# 强隔离：本轮只使用自己构造的库连接
unset YUDAO_DATABASE_URL YUDAO_REDIS_URL YUDAO_TEST_DATABASE_URL YUDAO_TEST_REDIS_URL

log() { printf '[e2e-python] %s\n' "$*" >&2; }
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

source "$REPO_ROOT/e2e/support/kingbase.sh"
source "$REPO_ROOT/e2e/support/compatible-db.sh"
if [[ "$DB_KIND" == oracle ]]; then
  DB_PRODUCT="oracle"
  DB_STARTER="start_oracle"
  DB_IMAGE="$ORACLE_IMAGE"
  INIT_SQL="$REPO_ROOT/sql/oracle/ruoyi-vue-pro.sql"
  source "$REPO_ROOT/e2e/support/oracle.sh"
elif [[ "$DB_KIND" =~ ^(highgo|opengauss|oceanbase|mogdb|gaussdb|vastbase|polardb|sqlserver)$ ]]; then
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
    DB_IMAGE="${MYSQL_IMAGE:-pingcap/tidb:v8.5.8}"
  elif [[ "$DB_KIND" == mariadb ]]; then
    DB_IMAGE="${MYSQL_IMAGE:-mariadb:11.4}"
  else
    DB_IMAGE="${MYSQL_IMAGE:-mysql:8.4}"
  fi
fi
[[ -f "$INIT_SQL" ]] || fail "找不到初始化脚本 $INIT_SQL"
command -v docker >/dev/null || fail "找不到 docker"
command -v python3 >/dev/null || fail "找不到 python3"
command -v openssl >/dev/null || fail "找不到 openssl"
command -v htpasswd >/dev/null || fail "找不到 htpasswd"
UV_CMD="$(command -v uv || true)"
[[ -n "$UV_CMD" ]] || UV_CMD="/opt/homebrew/bin/uv"
[[ -x "$UV_CMD" ]] || fail "找不到 uv"
docker_cmd version --format '{{.Server.Version}}' >/dev/null 2>&1 \
  || fail "Docker context $DOCKER_CONTEXT_NAME 不可用"

RUN_HEX="$(rand_hex 4)"
RUN_ID="$(date +%Y%m%d%H%M%S)-$RUN_HEX"
RUN_DIR="$E2E_DIR/target/runs/$RUN_ID"
CONTAINER_NAME="yudao-family-e2e-python-$RUN_HEX"
REDIS_CONTAINER_NAME="yudao-family-e2e-python-redis-$RUN_HEX"
RUN_LABEL="yudao-server-family.e2e-run=python-$RUN_ID"
DB_NAME="yudao_e2e_$(rand_hex 4)"
DB_USER="e2e_$(rand_hex 4)"
configure_db_client
REDIS_PASSWORD="$(rand_hex 16)"
CONTAINER_ID=""
REDIS_CONTAINER_ID=""
SERVER_PIDS=()
SUCCEEDED=0
# mssql-python 在 macOS 的 ODBC 动态库不会自动搜索 Homebrew 的 OpenSSL，白名单环境要显式传入。
MSSQL_ENV=()
if [[ "$DB_KIND" == sqlserver ]]; then
  # 白名单环境不带系统动态库；Rust provider 自带 ODBC 依赖，避免 macOS 上 msodbcsql18 找不到 OpenSSL。
  MSSQL_ENV+=("MSSQL_PYTHON_NATIVE_PROVIDER=mssql-odbc")
fi
if [[ "$DB_KIND" == sqlserver && "$(uname -s)" == Darwin ]]; then
  for openssl_lib in /opt/homebrew/opt/openssl@3/lib /usr/local/opt/openssl@3/lib; do
    if [[ -d "$openssl_lib" ]]; then
      MSSQL_ENV+=("DYLD_LIBRARY_PATH=$openssl_lib")
      break
    fi
  done
fi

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
  if [[ "$DB_KIND" == tidb ]]; then cleanup_tidb_client; fi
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
source "$REPO_ROOT/e2e/support/tidb.sh"
trap cleanup EXIT
if [[ $FILE_STORAGE -eq 1 ]]; then start_file_storage; fi
trap 'exit 130' INT
trap 'exit 143' TERM

log "run-id=$RUN_ID suite=$SUITE docker-context=$DOCKER_CONTEXT_NAME db=${DB_PRODUCT:-$DB_KIND} image=$DB_IMAGE redis=$REDIS_IMAGE"

# 依赖严格按 uv.lock；不改全局配置，只在 python/.venv 安装
sync_args=(--frozen)
for entry in "${SERVER_ENV[@]+"${SERVER_ENV[@]}"}"; do
  if [[ "$entry" =~ ^YUDAO_(WEBSOCKET|SSE)_SENDER_TYPE=(rabbitmq|kafka|rocketmq)$ ]]; then
    sync_args+=(--extra mq)
    break
  fi
done
[[ "$DB_KIND" == sqlserver ]] && sync_args+=(--extra sqlserver)
[[ "$DB_KIND" == oracle ]] && sync_args+=(--extra oracle)
(cd -- "$PY_DIR" && "$UV_CMD" sync "${sync_args[@]}") >"$RUN_DIR/uv-sync.log" 2>&1 \
  || { cat "$RUN_DIR/uv-sync.log" >&2; fail "uv sync --frozen 失败"; }
SERVER_PYTHON="$PY_DIR/.venv/bin/python"
[[ -x "$SERVER_PYTHON" ]] || fail "找不到 $SERVER_PYTHON"
log "服务解释器：$("$SERVER_PYTHON" -I -c 'import sys; print(sys.version.split()[0])')"

if [[ -n "$DB_STARTER" ]]; then
  "$DB_STARTER"
elif [[ "$DB_KIND" == kingbase ]]; then
  start_kingbase
elif [[ "$DB_KIND" == postgresql ]]; then
  CONTAINER_ID="$(docker_cmd run -d \
    --name "$CONTAINER_NAME" --label "$RUN_LABEL" \
    --env-file "$ENV_FILE" \
    -p 127.0.0.1::5432 \
    -v "$INIT_SQL:/docker-entrypoint-initdb.d/ruoyi-vue-pro.sql:ro" \
    "$DB_IMAGE")"
  DB_PORT="$(docker_cmd port "$CONTAINER_ID" 5432/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
elif [[ "$DB_KIND" == tidb ]]; then
  start_tidb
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
  if [[ "$DB_KIND" =~ ^(postgresql|kingbase|highgo|opengauss)$ ]]; then
    (export PGPASSWORD="$DB_PASSWORD"; docker_cmd exec -e PGPASSWORD "$CONTAINER_ID" \
      psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -At -v ON_ERROR_STOP=1 -c "$1")
  elif [[ "$DB_KIND" == sqlserver ]]; then
    sqlserver_query "$1"
  elif [[ "$DB_KIND" == oracle ]]; then
    docker_cmd exec -i "$CONTAINER_ID" sqlplus -L -s /nolog <<SQL
CONNECT ${DB_USER}/${DB_PASSWORD}@//localhost:1521/${ORACLE_SERVICE}
WHENEVER SQLERROR EXIT SQL.SQLCODE
SET HEADING OFF FEEDBACK OFF PAGESIZE 0
$1
EXIT;
SQL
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
elif [[ "$DB_KIND" == sqlserver ]]; then
  DB_VERSION="SQL Server $(db_query "SELECT SERVERPROPERTY('ProductVersion')")"
elif [[ "$DB_KIND" == oracle ]]; then
  ORACLE_VERSION_QUERY="SELECT version FROM product_component_version WHERE product LIKE 'Oracle Database' FETCH FIRST 1 ROWS ONLY"
  DB_VERSION="Oracle $(db_query "$ORACLE_VERSION_QUERY")"
else
  DB_VERSION="$DB_KIND $(db_query 'SELECT VERSION()')"
fi
log "$DB_VERSION 已就绪"
# 按部署步骤执行 python/deploy/postgresql-after-import.sql：原样 PostgreSQL 脚本的 system_tenant_seq 从 167 开始，
# 而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色，不执行时首次经接口新建租户报 1_002_002_001。
# 脚本只前移序列、可重复执行，根 SQL 不改（见 python/AGENTS.md 第 13 节）；此时服务尚未启动，没有其它写入方。
# --raw-import 时不执行，保留原样导入的序列，供 test_tenant_sequence.py 对照（其它建租户的用例会失败）。
if [[ "$DB_KIND" =~ ^(postgresql|kingbase|highgo|opengauss)$ ]]; then
  SEQ_BEFORE="$(db_query 'SELECT last_value, is_called FROM system_tenant_seq' | tr '|' ' ')"
  if [[ $RAW_IMPORT -eq 1 ]]; then
    log "--raw-import：不执行 postgresql-after-import.sql，system_tenant_seq 为 $SEQ_BEFORE"
  elif [[ "$DB_KIND" == opengauss ]]; then
    opengauss_after_import db_query
  else
    (export PGPASSWORD="$DB_PASSWORD"; docker_cmd exec -i -e PGPASSWORD "$CONTAINER_ID" \
      psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -At -q -v ON_ERROR_STOP=1 -f - \
      < "$PY_DIR/deploy/postgresql-after-import.sql") >"$RUN_DIR/after-import.log" 2>&1 \
      || { cat "$RUN_DIR/after-import.log" >&2; fail "执行 postgresql-after-import.sql 失败"; }
    log "已执行 postgresql-after-import.sql，system_tenant_seq 由 $SEQ_BEFORE 变为 $(db_query 'SELECT last_value, is_called FROM system_tenant_seq' | tr '|' ' ')（$(grep -o 'system_tenant_seq next=[0-9]* used=[0-9]*' "$RUN_DIR/after-import.log" || true)）"
  fi
  DATABASE_URL="postgres://$DB_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$DB_NAME"
elif [[ "$DB_KIND" == sqlserver ]]; then
  AFTER_IMPORT_OUTPUT="$(sqlserver_cmd "$DB_USER" "$DB_PASSWORD" -d "$DB_NAME" -h -1 -W <"$PY_DIR/deploy/sqlserver-after-import.sql")" \
    || fail "执行 python/deploy/sqlserver-after-import.sql 失败"
  log "已执行 sqlserver-after-import.sql：${AFTER_IMPORT_OUTPUT//$'\n'/ }"
  DATABASE_URL="sqlserver://$DB_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$DB_NAME?encrypt=false&trustServerCertificate=true"
elif [[ "$DB_KIND" == oracle ]]; then
  DATABASE_URL="oracle://$DB_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$ORACLE_SERVICE"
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
REDIS_URL="redis://:$REDIS_PASSWORD@127.0.0.1:$REDIS_PORT/0"

# 社交平台替身（只绑 127.0.0.1 随机端口）：服务经 YUDAO_SOCIAL_API_BASE_OVERRIDE 把平台请求改发到这里，不访问真实平台
SOCIAL_FAKE_PORT_FILE="$RUN_DIR/social-fake.port"
python3 -I -B "$REPO_ROOT/e2e/support/social_fake.py" "$SOCIAL_FAKE_PORT_FILE" </dev/null >"$RUN_DIR/social-fake.log" 2>&1 &
SOCIAL_FAKE_PID=$!
SERVER_PIDS+=("$SOCIAL_FAKE_PID")
deadline=$((SECONDS + SERVER_TIMEOUT_SECONDS))
until [[ -s "$SOCIAL_FAKE_PORT_FILE" ]]; do
  if ! kill -0 "$SOCIAL_FAKE_PID" 2>/dev/null; then
    tail -n 30 "$RUN_DIR/social-fake.log" >&2 || true
    fail "社交平台替身 pid=$SOCIAL_FAKE_PID 已退出"
  fi
  (( SECONDS < deadline )) || fail "社交平台替身在 ${SERVER_TIMEOUT_SECONDS} 秒内没有就绪"
  sleep 0.2
done
SOCIAL_FAKE_URL="http://127.0.0.1:$(cat "$SOCIAL_FAKE_PORT_FILE")"
log "社交平台替身 $SOCIAL_FAKE_URL"

# --server-env 里的 YUDAO_CAPTCHA_ENABLE（同名取最后一次），integration 套件也按它运行
CAPTCHA_ENABLE="true"
for entry in "${SERVER_ENV[@]+"${SERVER_ENV[@]}"}"; do
  case "$entry" in
    YUDAO_CAPTCHA_ENABLE=*) CAPTCHA_ENABLE="${entry#YUDAO_CAPTCHA_ENABLE=}" ;;
  esac
done

run_integration() {
  log "运行真库集成测试（pytest -m \"$PYTEST_MARK\"）"
  set +e
  (
    cd -- "$PY_DIR"
    env -i PATH="/usr/bin:/bin:/usr/sbin:/sbin" HOME="$RUN_DIR" LANG="${LANG:-C.UTF-8}" \
      "${MSSQL_ENV[@]+"${MSSQL_ENV[@]}"}" \
      YUDAO_TEST_DATABASE_URL="$DATABASE_URL" \
      YUDAO_TEST_REDIS_URL="$REDIS_URL" \
      YUDAO_TEST_CAPTCHA_ENABLE="$CAPTCHA_ENABLE" \
      "$SERVER_PYTHON" -B -m pytest -m "$PYTEST_MARK" -p no:cacheprovider -v
  ) 2>&1 | tee "$RUN_DIR/pytest.log" >&2
  local status=${PIPESTATUS[0]}
  set -e
  [[ $status -eq 0 ]] || fail "集成测试未全部通过（见 $RUN_DIR/pytest.log）"
}

# 白名单环境：调用方的其它变量（YUDAO_*、代理等）不传给服务。
# 用法：start_server <验证码类型> <日志文件>；设置 STARTED_PID
# 日志文件由父进程先建好：后台子进程的重定向在 fork 之后才执行，
# 高负载下 wait_server 可能先读到不存在的文件，在 pipefail 下直接失败。
start_server() {
  : >"$2"
  (
    cd -- "$PY_DIR"
    exec env -i \
      PATH="/usr/bin:/bin:/usr/sbin:/sbin" HOME="$RUN_DIR" LANG="${LANG:-C.UTF-8}" \
      "${MSSQL_ENV[@]+"${MSSQL_ENV[@]}"}" \
      YUDAO_DATABASE_URL="$DATABASE_URL" \
      YUDAO_REDIS_URL="$REDIS_URL" \
      YUDAO_SERVER_ADDR="127.0.0.1:0" \
      YUDAO_LOG_LEVEL="$SERVER_LOG_LEVEL" \
      YUDAO_SOCIAL_API_BASE_OVERRIDE="$SOCIAL_FAKE_URL" \
      "${SERVER_ENV[@]+"${SERVER_ENV[@]}"}" \
      YUDAO_CAPTCHA_TYPE="$1" \
      "$SERVER_PYTHON" -B -m app.main
  ) </dev/null >"$2" 2>&1 &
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
      app_addr="$(sed -n 's/.*"msg": "开始监听".*"addr": "\(127\.0\.0\.1:[0-9][0-9]*\)".*/\1/p' "$server_log" | head -n 1)"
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

run_e2e() {
  source "$REPO_ROOT/e2e/support/job-fixture.sh"
  seed_startup_job db_query "$DB_KIND"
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
  local server_env_lines=""
  if [[ ${#SERVER_ENV[@]} -gt 0 ]]; then
    server_env_lines="$(printf '%s\n' "${SERVER_ENV[@]}")"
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
      E2E_DOCKER_CONTEXT="$DOCKER_CONTEXT_NAME" \
      E2E_DB_KIND="$DB_KIND" \
      E2E_DB_CONTAINER="${TIDB_CLIENT_ID:-$CONTAINER_ID}" \
      E2E_DB_NAME="$DB_NAME" \
      E2E_DB_PORT="$DB_PORT" \
      E2E_DB_USER="$DB_USER" \
      E2E_DB_PASSWORD="$DB_PASSWORD" \
      E2E_REDIS_CONTAINER="$REDIS_CONTAINER_ID" \
      E2E_REDIS_PASSWORD="$REDIS_PASSWORD" \
      E2E_SERVER_ENV="$server_env_lines" \
      E2E_SOCIAL_FAKE_URL="$SOCIAL_FAKE_URL" \
      E2E_RAW_IMPORT="$RAW_IMPORT" \
      "${FILE_STORAGE_ENV[@]+"${FILE_STORAGE_ENV[@]}"}" \
    E2E_NATIVE="${E2E_NATIVE:-}" E2E_ONLY="${E2E_ONLY:-}" python3 -I -B "$REPO_ROOT/e2e/run_tests.py" python --pattern "$TEST_PATTERN"
  ) 2>&1 | tee "$RUN_DIR/unittest.log" >&2
  local status=${PIPESTATUS[0]}
  set -e
  [[ $status -eq 0 ]] || fail "用例未全部通过（见 $RUN_DIR/unittest.log）"

  # 日志级别生效：除固定输出的「开始监听」一行外，三个实例的日志里没有低于所选级别的记录
  local blocked
  case "$SERVER_LOG_LEVEL" in
    info) blocked='"level": "DEBUG"' ;;
    warn) blocked='"level": "(DEBUG|INFO)"' ;;
    error) blocked='"level": "(DEBUG|INFO|WARN)"' ;;
    *) blocked='' ;;
  esac
  if [[ -n "$blocked" ]]; then
    for server_log in "$RUN_DIR"/server-*.log; do
      if grep -E "$blocked" "$server_log" | grep -v '开始监听' >/dev/null; then
        fail "日志级别 $SERVER_LOG_LEVEL 未生效：$server_log 有更低级别的记录"
      fi
    done
    log "日志级别 $SERVER_LOG_LEVEL 已生效（三个实例的日志里没有更低级别的记录）"
  fi
}

case "$SUITE" in
  integration) run_integration ;;
  e2e) run_e2e ;;
  all) run_integration; run_e2e ;;
esac
SUCCEEDED=1
log "全部用例通过（suite=${SUITE}，${DB_VERSION}，Redis ${REDIS_VERSION}）"
