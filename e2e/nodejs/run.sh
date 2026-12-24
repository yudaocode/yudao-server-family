#!/usr/bin/env bash
# Node.js 服务的 HTTP E2E 入口。用法见 --help。
set -euo pipefail

usage() {
  cat <<'EOF'
用法：e2e/nodejs/run.sh [选项]

运行 Node.js 服务的 HTTP E2E（当前只有 HTTP 用例，没有浏览器用例）。每次运行：
  1. 用 nodejs/.node-version 指定的 Node 与锁文件里的依赖构建 nodejs（pnpm build，不改依赖）；
     传 --skip-build 时直接使用已有的 nodejs/dist；
  2. 在指定的 Docker context 新建专用的数据库（MySQL 或 PostgreSQL，见 --db）与 Redis 容器，只绑定 127.0.0.1
     的随机端口，库名、账号、密码随机生成，用仓库根 sql/mysql/ruoyi-vue-pro.sql 或
     sql/postgresql/ruoyi-vue-pro.sql（只读挂载，不复制、不改写）初始化；PostgreSQL 导入后执行部署
     步骤 nodejs/scripts/postgresql-after-import.sql，把租户与令牌序列推过已用的编号（原样脚本的租户序列从 167
     开始，与种子角色的租户编号重叠）；
     MySQL 另建一个只给用例用的监控账号（PROCESS 与 performance_schema 锁表只读），用于确认并发用例确实等过锁
     （PostgreSQL 的 pg_blocking_pids、pg_stat_activity 对同一账号的会话可见，用例直接用本轮账号）；
  3. 用白名单环境（env -i，只传 PATH、HOME、LANG、本脚本构造的连接串和 --server-env）在同一份库与 Redis
     上启动三个服务实例，验证码类型分别为 blockPuzzle（主实例）、clickWord、pictureWord；均监听
     127.0.0.1:0，脚本从服务日志的「开始监听」一行读出实际地址；不读取、不传递调用方的 YUDAO_* 变量；
  4. 用 Python 标准库运行 e2e/tests 和 e2e/nodejs 的用例，只通过 HTTP 访问服务，测试数据由用例现场写入；
  5. 无论成功失败，停止本轮启动的服务，删除本轮创建的两个容器及其匿名卷（按本轮唯一名称与标签查找）。

选项：
  --node PATH             Node 可执行文件，默认 PATH 中的 node（主版本须与 nodejs/.node-version 一致）
  --skip-build            不构建，直接使用 nodejs/dist
  --docker-context NAME   Docker context，默认 desktop-linux；忽略 DOCKER_HOST、DOCKER_CONTEXT
  --db KIND               数据库：mysql（默认）、mariadb、tidb、oceanbase、postgresql、polardb、kingbase、highgo、
                          opengauss、mogdb、gaussdb、vastbase 或 sqlserver
  --mysql-image IMAGE     MySQL 镜像，默认 mysql:8.4 或 mariadb:11.4
  --tidb-image IMAGE      TiDB 镜像
  --kingbase-image IMAGE  金仓 PG 模式镜像
  --postgres-image IMAGE  PostgreSQL 镜像，默认 postgres:17-alpine
  --redis-image IMAGE     Redis 镜像，默认 redis:7-alpine
  --file-storage          启动本轮独立的 MinIO、FTP、SFTP 服务
  --server-env KEY=VALUE  追加给三个服务实例的环境变量（只允许 YUDAO_ 开头的非连接串配置，
                          不能覆盖 YUDAO_CAPTCHA_TYPE、YUDAO_LOG_LEVEL），可重复；值可以含空格，
                          不能含换行。例如 --server-env YUDAO_CAPTCHA_ENABLE=false 时用例按关闭验证码断言
  --log-level LEVEL       服务日志级别 debug/info/warn/error（不区分大小写），默认 info；
                          服务的「开始监听」一行固定输出，任何级别都能发现随机端口
  --pattern GLOB          只跑匹配的用例文件（匹配公共与专属用例），默认 test_*.py；不是默认值时跳过
                          「主实例记过 SyntaxError 系统异常」这项只有全量用例才能满足的后置检查
  --keep-logs             成功时也保留本轮日志（失败时总是保留）
  -h, --help              显示本说明

依赖：bash、docker、python3（3.9 及以上）、openssl、htpasswd；构建时还需要 pnpm（与 node 同目录或在 PATH 中）。
超时：数据库初始化 180 秒，服务启动 600 秒（实测负载 150 时只加载模块就要 220 秒），超时即失败。
日志：e2e/nodejs/target/runs/<run-id>/（build.log、server-block-puzzle.log、server-click-word.log、
  server-picture-word.log、unittest.log、db.log、redis.log）。
EOF
}

E2E_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$E2E_DIR/../.." && pwd)"
NODE_DIR="$REPO_ROOT/nodejs"
NODE_BIN=""
SKIP_BUILD=0
DOCKER_CONTEXT_NAME="desktop-linux"
DB_KIND="mysql"
MYSQL_IMAGE=""
TIDB_IMAGE="pingcap/tidb:v8.5.8"
KINGBASE_IMAGE=""
POSTGRES_IMAGE="postgres:17-alpine"
REDIS_IMAGE="redis:7-alpine"
FILE_STORAGE=0
SERVER_ENV=()
SERVER_LOG_LEVEL="info"
KEEP_LOGS=0
TEST_PATTERN="test_*.py"
DB_TIMEOUT_SECONDS=180
SERVER_TIMEOUT_SECONDS=600

while [[ $# -gt 0 ]]; do
  case "$1" in
    --node) NODE_BIN="${2:?--node 需要参数}"; shift 2 ;;
    --skip-build) SKIP_BUILD=1; shift ;;
    --docker-context) DOCKER_CONTEXT_NAME="${2:?--docker-context 需要参数}"; shift 2 ;;
    --db)
      DB_KIND="${2:?--db 需要参数}"
      [[ "$DB_KIND" =~ ^(mysql|mariadb|tidb|oceanbase|postgresql|polardb|kingbase|highgo|opengauss|mogdb|gaussdb|vastbase|sqlserver)$ ]] || { echo "--db 不支持 $DB_KIND（见 --help）" >&2; exit 2; }
      shift 2 ;;
    --mysql-image) MYSQL_IMAGE="${2:?--mysql-image 需要参数}"; shift 2 ;;
    --tidb-image) TIDB_IMAGE="${2:?--tidb-image 需要参数}"; shift 2 ;;
    --kingbase-image) KINGBASE_IMAGE="${2:?--kingbase-image 需要参数}"; shift 2 ;;
    --postgres-image) POSTGRES_IMAGE="${2:?--postgres-image 需要参数}"; shift 2 ;;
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
    --pattern)
      TEST_PATTERN="${2:?--pattern 需要参数}"
      [[ "$TEST_PATTERN" == test_*.py ]] || { echo "--pattern 须形如 test_*.py：$TEST_PATTERN" >&2; exit 2; }
      shift 2 ;;
    --keep-logs) KEEP_LOGS=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数：$1（见 --help）" >&2; exit 2 ;;
  esac
done

# 强隔离：本轮只使用自己构造的库连接
unset YUDAO_DATABASE_URL YUDAO_REDIS_URL YUDAO_TEST_DATABASE_URL YUDAO_TEST_REDIS_URL

log() { printf '[e2e-nodejs] %s\n' "$*" >&2; }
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
if [[ "$DB_KIND" =~ ^(highgo|opengauss|oceanbase|mogdb|gaussdb|vastbase|polardb|sqlserver)$ ]]; then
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
[[ -f "$INIT_SQL" ]] || fail "找不到初始化脚本 $INIT_SQL"
command -v docker >/dev/null || fail "找不到 docker"
command -v python3 >/dev/null || fail "找不到 python3"
command -v openssl >/dev/null || fail "找不到 openssl"
command -v htpasswd >/dev/null || fail "找不到 htpasswd"
docker_cmd version --format '{{.Server.Version}}' >/dev/null 2>&1 \
  || fail "Docker context $DOCKER_CONTEXT_NAME 不可用"

[[ -n "$NODE_BIN" ]] || NODE_BIN="$(command -v node || true)"
[[ -x "$NODE_BIN" ]] || fail "找不到 node，先安装 nodejs/.node-version 指定的版本或传 --node"
NODE_BIN="$(cd -- "$(dirname -- "$NODE_BIN")" && pwd)/$(basename -- "$NODE_BIN")"
EXPECTED_NODE="$(tr -d '[:space:]' <"$NODE_DIR/.node-version")"
ACTUAL_NODE="$("$NODE_BIN" -p 'process.versions.node')"
[[ "${ACTUAL_NODE%%.*}" == "${EXPECTED_NODE%%.*}" ]] \
  || fail "Node 主版本不符：需要 ${EXPECTED_NODE}，实际 ${ACTUAL_NODE}（${NODE_BIN}）"

RUN_HEX="$(rand_hex 4)"
RUN_ID="$(date +%Y%m%d%H%M%S)-$RUN_HEX"
RUN_DIR="$E2E_DIR/target/runs/$RUN_ID"
CONTAINER_NAME="yudao-family-e2e-nodejs-$RUN_HEX"
REDIS_CONTAINER_NAME="yudao-family-e2e-nodejs-redis-$RUN_HEX"
RUN_LABEL="yudao-server-family.e2e-run=nodejs-$RUN_ID"
DB_NAME="yudao_e2e_$(rand_hex 4)"
DB_USER="e2e_$(rand_hex 4)"
configure_db_client
# 用例观察行锁等待用的监控账号（只传给用例，服务不用）
DB_MONITOR_USER="e2e_mon_$(rand_hex 4)"
DB_MONITOR_PASSWORD="$(rand_hex 16)"
REDIS_PASSWORD="$(rand_hex 16)"
# 日志脱敏探针：test_log_redaction.py 把它放进畸形请求体，结束后检查服务日志里没有它。
# 以 zq 开头（不是十六进制），不会与令牌、编号等日志内容偶然重合；共 6 位，完整落在 V8 报错带出的原文片段里
LOG_PROBE="zq$(rand_hex 2)"
CONTAINER_ID=""
REDIS_CONTAINER_ID=""
SERVER_PIDS=()
SUCCEEDED=0

mkdir -p "$RUN_DIR"
chmod 700 "$RUN_DIR"
if [[ "$DB_PRODUCT" == gaussdb ]]; then
  # GaussDB 内置 dual 视图，导入时跳过脚本开头建 dual 表的一段，做法同 sql/tools/gaussdb/create_schema.sh
  awk '/^-- Table structure for dual$/ { skip = 1 } !skip { print } /^-- @formatter:on$/ { skip = 0 }' "$INIT_SQL" >"$RUN_DIR/init.sql"
  INIT_SQL="$RUN_DIR/init.sql"
fi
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

remove_container() {
  local id=$1 name=$2 log_file=$3
  if [[ -z "$id" ]]; then
    # docker run 中途失败时按本轮唯一的名称和标签查找，避免误删其它容器
    id="$(docker_cmd ps -aq --filter "name=^/${name}$" --filter "label=$RUN_LABEL" 2>/dev/null || true)"
  fi
  if [[ -n "$id" ]]; then
    docker_cmd logs "$id" >"$log_file" 2>&1 || true
    if docker_cmd rm -f -v "$id" >/dev/null; then
      log "已删除容器 $name"
    else
      log "警告：删除容器 $name 失败，请手动处理"
    fi
  fi
}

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
  remove_container "$CONTAINER_ID" "$CONTAINER_NAME" "$RUN_DIR/db.log"
  remove_container "$REDIS_CONTAINER_ID" "$REDIS_CONTAINER_NAME" "$RUN_DIR/redis.log"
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

log "run-id=$RUN_ID docker-context=$DOCKER_CONTEXT_NAME db=${DB_PRODUCT:-$DB_KIND} image=$DB_IMAGE redis=$REDIS_IMAGE node=$ACTUAL_NODE"

if [[ $SKIP_BUILD -eq 0 ]]; then
  NODE_PATH_DIR="$(dirname -- "$NODE_BIN")"
  PNPM_BIN="$NODE_PATH_DIR/pnpm"
  [[ -x "$PNPM_BIN" ]] || PNPM_BIN="$(command -v pnpm || true)"
  [[ -n "$PNPM_BIN" ]] || fail "找不到 pnpm，先安装或传 --skip-build"
  # 在 nodejs/ 里取版本：pnpm 按 package.json 的 packageManager 切换到锁定版本
  log "构建服务：pnpm $(cd -- "$NODE_DIR" && PATH="$NODE_PATH_DIR:$PATH" "$PNPM_BIN" --version)"
  (cd -- "$NODE_DIR" && PATH="$NODE_PATH_DIR:$PATH" "$PNPM_BIN" install --frozen-lockfile --offline \
    && PATH="$NODE_PATH_DIR:$PATH" "$PNPM_BIN" build) \
    >"$RUN_DIR/build.log" 2>&1 || { cat "$RUN_DIR/build.log" >&2; fail "构建失败"; }
fi
[[ -f "$NODE_DIR/dist/main.js" ]] || fail "找不到 $NODE_DIR/dist/main.js，先构建"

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

db_query() {
  if [[ "$DB_KIND" =~ ^(postgresql|kingbase|highgo|opengauss)$ ]]; then
    (export PGPASSWORD="$DB_PASSWORD"; docker_cmd exec -e PGPASSWORD "$CONTAINER_ID" \
      psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -At -v ON_ERROR_STOP=1 -c "$1")
  elif [[ "$DB_KIND" == sqlserver ]]; then
    sqlserver_query "$1"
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
else
  DB_VERSION="$DB_KIND $(db_query 'SELECT VERSION()')"
fi
log "${DB_PRODUCT:-$DB_KIND}：$DB_VERSION 已就绪"
source "$REPO_ROOT/e2e/support/job-fixture.sh"
seed_startup_job db_query "$DB_KIND"
if [[ "$DB_KIND" =~ ^(postgresql|kingbase|highgo|opengauss)$ ]]; then
  if [[ "$DB_KIND" == opengauss ]]; then
    opengauss_after_import db_query
  else
    # 部署步骤：原样 PostgreSQL 脚本的 system_tenant_seq 从 167 开始，而种子 system_role 已有 tenant_id 为
    # 167～172 的「租户管理员」角色，用例经接口新建的租户落到这些编号上会报 1_002_002_001。执行部署方的序列校准
    # 脚本 nodejs/scripts/postgresql-after-import.sql（只前移，见 nodejs/AGENTS.md 第 6 节），根 SQL 不改。
    # 本轮账号是镜像的初始超级用户，即部署账号。
    (export PGPASSWORD="$DB_PASSWORD"; docker_cmd exec -i -e PGPASSWORD "$CONTAINER_ID" \
      psql -X -q -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -v ON_ERROR_STOP=1 -f - \
      < "$NODE_DIR/scripts/postgresql-after-import.sql") >"$RUN_DIR/postgresql-after-import.log" 2>&1 \
      || { cat "$RUN_DIR/postgresql-after-import.log" >&2; fail "执行 nodejs/scripts/postgresql-after-import.sql 失败"; }
    log "序列校准：$(grep -o 'system_[a-z0-9_]*_seq next=[0-9]* used=[0-9]*' "$RUN_DIR/postgresql-after-import.log" | paste -sd ';' -)"
  fi
  # pg_blocking_pids、pg_stat_activity 对同一账号的会话可见，用例的锁观察直接用本轮账号
  DB_MONITOR_USER="$DB_USER"
  DB_MONITOR_PASSWORD="$DB_PASSWORD"
  DATABASE_URL="postgres://$DB_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$DB_NAME"
elif [[ "$DB_KIND" == sqlserver ]]; then
  # 部署步骤，原因同上：租户自增值推过种子数据里已用的租户编号
  AFTER_IMPORT="$(sqlserver_cmd "$DB_USER" "$DB_PASSWORD" -d "$DB_NAME" -h -1 -W <"$NODE_DIR/scripts/sqlserver-after-import.sql")" \
    || fail "执行 nodejs/scripts/sqlserver-after-import.sql 失败"
  log "自增值校准：$AFTER_IMPORT"
  # 本轮账号有 VIEW SERVER STATE，锁观察同样直接用它；容器用自签名证书
  DB_MONITOR_USER="$DB_USER"
  DB_MONITOR_PASSWORD="$DB_PASSWORD"
  DATABASE_URL="sqlserver://$DB_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$DB_NAME?trustServerCertificate=true"
else
  # 监控账号：PROCESS 加 performance_schema 两张锁表的只读权限，用例据此确认被测请求等的是后台事务的锁。
  # 在容器里用 root 经本地套接字创建，root 密码只在容器环境里，语句走标准输入、不出现在命令行
  {
    printf "CREATE USER '%s'@'%%' IDENTIFIED BY '%s'; GRANT PROCESS ON *.* TO '%s'@'%%';\n" \
      "$DB_MONITOR_USER" "$DB_MONITOR_PASSWORD" "$DB_MONITOR_USER"
    if [[ "$DB_KIND" == mysql ]]; then
      printf "GRANT SELECT ON performance_schema.data_lock_waits TO '%s'@'%%'; GRANT SELECT ON performance_schema.data_locks TO '%s'@'%%';\n" \
        "$DB_MONITOR_USER" "$DB_MONITOR_USER"
    fi
  } | docker_cmd exec -i "${TIDB_CLIENT_ID:-$CONTAINER_ID}" sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec "$1" -h127.0.0.1 -uroot' sh "$MYSQL_CLIENT" >/dev/null \
    || fail "创建监控账号失败"
  DATABASE_URL="$MYSQL_CLIENT://$DB_URL_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$DB_NAME"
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
python3 -I -B "$REPO_ROOT/e2e/support/social_fake.py" "$SOCIAL_FAKE_PORT_FILE" </dev/null >"$RUN_DIR/social-fake.log" 2>&1 &
SOCIAL_FAKE_PID=$!
SERVER_PIDS+=("$SOCIAL_FAKE_PID")
deadline=$((SECONDS + SERVER_TIMEOUT_SECONDS))
until [[ -s "$SOCIAL_FAKE_PORT_FILE" ]]; do
  if ! kill -0 "$SOCIAL_FAKE_PID" 2>/dev/null; then
    tail -n 30 "$RUN_DIR/social-fake.log" >&2 || true
    fail "社交平台替身已退出"
  fi
  (( SECONDS < deadline )) || fail "社交平台替身在 ${SERVER_TIMEOUT_SECONDS} 秒内没有就绪"
  sleep 0.2
done
SOCIAL_FAKE_URL="http://127.0.0.1:$(cat "$SOCIAL_FAKE_PORT_FILE")"
log "社交平台替身 $SOCIAL_FAKE_URL"

# 白名单环境：调用方的其它变量（YUDAO_*、NODE_OPTIONS、代理等）不传给服务。
# 用法：start_server <验证码类型> <日志文件>；设置 STARTED_PID
start_server() {
  (
    cd -- "$NODE_DIR"
    exec env -i \
      PATH="/usr/bin:/bin:/usr/sbin:/sbin" HOME="$RUN_DIR" LANG="${LANG:-C.UTF-8}" \
      YUDAO_DATABASE_URL="$DATABASE_URL" \
      YUDAO_REDIS_URL="redis://:$REDIS_PASSWORD@127.0.0.1:$REDIS_PORT/0" \
      YUDAO_SERVER_ADDR="127.0.0.1:0" \
      YUDAO_LOG_LEVEL="$SERVER_LOG_LEVEL" \
      YUDAO_SOCIAL_API_BASE_OVERRIDE="$SOCIAL_FAKE_URL" \
      "${SERVER_ENV[@]+"${SERVER_ENV[@]}"}" \
      YUDAO_CAPTCHA_TYPE="$1" \
      "$NODE_BIN" dist/main.js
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
      # pino 的 JSON 行：{"level":30,...,"addr":"127.0.0.1:端口","msg":"开始监听"}
      # 服务还没写出这一行时 grep 返回 1，不能让 pipefail 加 set -e 结束脚本
      app_addr="$( (grep '"msg":"开始监听"' "$server_log" || true) \
        | sed -n 's/.*"addr":"\(127\.0\.0\.1:[0-9][0-9]*\)".*/\1/p' | head -n 1)"
      [[ -n "$app_addr" ]] && READY_URL="http://$app_addr" && log "服务 pid=$pid 监听 $READY_URL"
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
      tail -n 30 "$server_log" >&2 || true
      fail "服务进程 pid=$pid 已退出"
    fi
    if (( SECONDS >= deadline )); then
      tail -n 30 "$server_log" >&2 || true
      # 用掉的 CPU 时间能区分“启动慢”和“卡在等待”
      ps -o pid,stat,etime,time -p "$pid" >&2 || true
      uptime >&2 || true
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
    E2E_DB_MONITOR_USER="$DB_MONITOR_USER" \
    E2E_DB_MONITOR_PASSWORD="$DB_MONITOR_PASSWORD" \
    E2E_REDIS_CONTAINER="$REDIS_CONTAINER_ID" \
    E2E_REDIS_PASSWORD="$REDIS_PASSWORD" \
    E2E_LOG_PROBE="$LOG_PROBE" \
    E2E_SOCIAL_FAKE_URL="$SOCIAL_FAKE_URL" \
    E2E_SERVER_ENV="$SERVER_ENV_LINES" \
    E2E_SERVER_ENV_COUNT="${#SERVER_ENV[@]}" \
    "${FILE_STORAGE_ENV[@]+"${FILE_STORAGE_ENV[@]}"}" \
    E2E_NATIVE="${E2E_NATIVE:-}" E2E_ONLY="${E2E_ONLY:-}" python3 -I -B "$REPO_ROOT/e2e/run_tests.py" nodejs --pattern "$TEST_PATTERN"
) 2>&1 | tee "$RUN_DIR/unittest.log" >&2
TEST_STATUS=${PIPESTATUS[0]}
set -e
[[ $TEST_STATUS -eq 0 ]] || fail "用例未全部通过（见 $RUN_DIR/unittest.log）"

# 权限码漏判：处理函数没有调用 authorize、tenantScope、dataScope 时兜底拦截器记一条 ERROR（任何日志级别都输出），
# 兜底只防结果泄露、不防写入，出现即失败
for server_log in "$RUN_DIR"/server-*.log; do
  if grep -F '处理函数没有判定权限码' "$server_log" >/dev/null; then
    fail "权限码漏判：$server_log 有「处理函数没有判定权限码」记录"
  fi
done
log "权限码判定齐全（三个实例的日志里没有「处理函数没有判定权限码」）"

# 日志脱敏：畸形请求体里的探针不进入任何实例的日志；全量运行时主实例应记录流式 JSON 解析失败引起的系统异常
# （error 级别，任何日志级别都输出）
for server_log in "$RUN_DIR"/server-*.log; do
  if grep -F "$LOG_PROBE" "$server_log" >/dev/null; then
    fail "日志脱敏未生效：$server_log 出现了请求体探针"
  fi
done
if [[ "$TEST_PATTERN" == "test_*.py" && ( -z "${E2E_ONLY:-}" || "${E2E_ONLY:-}" == *test_log_redaction* ) ]]; then
  # json-stream.ts 对畸形 JSON 抛出固定消息的 SystemError。两种畸形请求都应在登录路径留下记录。
  awk '
    /"path":"\/admin-api\/system\/auth\/login"/ && /"msg":"系统异常"/ &&
    /"type":"SystemError"/ && /"message":"请求体 JSON 格式不正确"/ { count++ }
    END { exit (count < 2) }
  ' "$RUN_DIR/server-block-puzzle.log" || fail "登录路径的 JSON 解析异常日志不足两条，日志脱敏检查未覆盖两种请求"
  log "日志脱敏已生效（三个实例的日志里没有请求体探针，解析失败按系统异常记录）"
else
  log "日志里没有请求体探针（只跑 ${TEST_PATTERN}，跳过 JSON 解析异常记录检查）"
fi

# 日志级别生效：除固定输出的「开始监听」一行外，三个实例的日志里没有低于所选级别的记录（pino 数值级别）
case "$SERVER_LOG_LEVEL" in
  info) BLOCKED_LEVELS='"level":20' ;;
  warn) BLOCKED_LEVELS='"level":(20|30)' ;;
  error) BLOCKED_LEVELS='"level":(20|30|40)' ;;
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
log "全部用例通过（${DB_PRODUCT:-$DB_KIND}：${DB_VERSION}，Redis ${REDIS_VERSION}）"
