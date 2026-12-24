#!/usr/bin/env bash
# PHP（ThinkPHP 8.1 + PHP-FPM）的 HTTP E2E 入口。用法见 --help。
set -euo pipefail

usage() {
  cat <<'EOF'
用法：e2e/php/run.sh [选项] [用例模块...]

运行 PHP 服务的 HTTP E2E。每次运行：
  1. 在指定的 Docker context 新建本轮专用的网络、数据库（见 --db）、Redis 容器；库名、账号、
     密码随机生成，用仓库根 sql/ 下对应脚本初始化；PostgreSQL、金仓 导入后按部署步骤执行 php/deploy/postgresql-after-import.sql 校准序列（--raw-import 时不执行）；
     金仓与 TiDB 另绑定宿主机 127.0.0.1 随机端口；
  2. 起三个 PHP-FPM 容器（镜像 yudao-family-php:8.4-ftp，php/ 只读挂载，php/docker/php.ini 只读挂载覆盖镜像里的
     同一份，改了 php.ini 不必重建镜像），验证码类型分别为 blockPuzzle、
     clickWord、pictureWord，只传本脚本构造的 YUDAO_* 配置与 --server-env；本轮日志目录下的 local-files/
     以 /var/yudao-e2e-files 读写挂载进三个容器，供本地磁盘文件存储的用例使用，结束时删除；
  3. 起一个 Workerman 推送网关容器（php think yudao:gateway：Channel 服务与 /infra/ws、/infra/sse/* 网关，
     只在本轮网络内监听），三个 FPM 经 Channel 把推送交给它；
  4. 起一个定时任务调度进程容器（php think yudao:job：时钟、对账、Channel 控制命令，处理器在它拉起的执行进程里运行，
     连本轮的数据库 与网关里的 Channel 服务，不监听端口，docker stop 的等待期 30 秒）；对账间隔默认 250ms
     （YUDAO_JOB_RECONCILE_INTERVAL，--server-env 可改，服务默认是 1 秒），让用例不必久等；
  5. 起一个 nginx 容器，三个端口分别转给三个 FPM，/infra/ws、/infra/sse/connect、/infra/sse/close 转给网关，
     只绑定 127.0.0.1 的随机端口；
  6. 在宿主机起社交平台替身（e2e/support/social_fake.py，只绑 127.0.0.1 随机端口，只实现钉钉新版的换码与取用户）：
     FPM 经测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE=http://host.docker.internal:端口 把平台请求改发到它，
     用例经 E2E_SOCIAL_FAKE_URL 读它的调用记录；不访问真实平台；邮件用例的 SMTP 接收端在用例进程里（只绑
     127.0.0.1），账号地址由 公共 SMTP 夹具 改成 E2E_MAIL_SMTP_HOST=host.docker.internal；
  7. 用 Python 标准库运行用例（e2e/run_tests.py）：默认运行全部公共 HTTP 用例；也可以在命令行列出模块名；
  8. 无论成功失败，删除本轮创建的容器与网络（按本轮唯一名称与标签查找），停止社交平台替身。

选项：
  --docker-context NAME   Docker context，默认 desktop-linux；忽略 DOCKER_HOST、DOCKER_CONTEXT
  --php-image IMAGE       PHP-FPM 镜像，默认 yudao-family-php:8.4-ftp（php/docker/php.Dockerfile）
  --db KIND               数据库：mysql（默认）、mariadb、tidb、oceanbase、postgresql、polardb、kingbase、highgo、
                          opengauss、mogdb、gaussdb 或 vastbase
  --mysql-image IMAGE     默认 mysql:8.4 或 mariadb:11.4
  --postgres-image IMAGE  默认 postgres:17-alpine
  --redis-image IMAGE     默认 redis:7-alpine
  --nginx-image IMAGE     默认 nginx:1.28-alpine
  --server-env KEY=VALUE  追加给三个 FPM 与网关的配置（只允许 YUDAO_ 开头、非连接串、非验证码类型、
                          非网关与 Channel 地址、非社交平台替身地址），可重复；如 YUDAO_SSE_ENABLE=true、
                          YUDAO_SSE_HEARTBEAT_INTERVAL=1s、YUDAO_PUSH_RECHECK_INTERVAL=1s
  --log-level LEVEL       服务日志级别 debug/info/warn/error，默认 info
  --integration           先在本轮专用库上运行 PHPUnit integration 套件（php/tests/Integration），再跑 HTTP 用例
  --skip-http             不起 FPM 与 nginx、不跑 HTTP 用例（与 --integration 一起只跑集成套件）
  --file-storage          另在本轮网络里起专用的 MinIO（S3）、SFTP、FTP 容器（凭据随机、经 --env-file 与只读挂载传入，
                          端口只绑 127.0.0.1，FTP 被动端口与宿主同号映射），并把 test_infra_file_storage、
                          test_storage_protocols 加入用例；服务写容器名地址（E2E_FILE_*），用例进程经映射端口访问
                          （E2E_FILE_HOST_MAP，见 e2e/php/storage_hosts.py）；结束时随其它容器删除
  --raw-import            PostgreSQL 导入后不执行校准脚本，保留原样导入的序列（只用来回归原样导入的部署前提，
                          如单跑 test_php_pg_sequence；默认模块会在接口建租户时报 1_002_002_001）
  --keep-logs             成功时也保留本轮日志（失败时总是保留）
  --log-dir DIR           日志的上级目录，默认 e2e/php/target/runs（已被 .gitignore 忽略）；本轮写到 DIR/<run-id>/
  -h, --help              显示本说明

依赖：bash、docker、python3（3.9 及以上）、openssl、htpasswd；php/vendor 已由 php/bin/dev composer install 安装。
日志：e2e/php/target/runs/<run-id>/（fpm-*.log、gateway.log、scheduler.log、nginx.log、mysql.log 或 postgres.log、redis.log、
  phpunit-integration.log、social-fake.log、unittest.log）。nginx 访问日志不记查询串。
EOF
}

E2E_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$E2E_DIR/../.." && pwd)"
PHP_DIR="$REPO_ROOT/php"
DOCKER_CONTEXT_NAME="desktop-linux"
PHP_IMAGE="yudao-family-php:8.4-ftp"
DB_KIND="mysql"
MYSQL_IMAGE=""
POSTGRES_IMAGE="postgres:17-alpine"
REDIS_IMAGE="redis:7-alpine"
NGINX_IMAGE="nginx:1.28-alpine"
SERVER_ENV=()
SERVER_LOG_LEVEL="info"
KEEP_LOGS=0
RUN_INTEGRATION=0
SKIP_HTTP=0
FILE_STORAGE=0
PG_RAW_SEQUENCE=0
MINIO_IMAGE="minio/minio:RELEASE.2024-05-28T17-19-04Z"
SFTP_IMAGE="atmoz/sftp:latest"
FTP_IMAGE="delfer/alpine-ftp-server:latest"
MODULES=()
LOG_BASE=""
DB_TIMEOUT_SECONDS=240
SERVER_TIMEOUT_SECONDS=60

while [[ $# -gt 0 ]]; do
  case "$1" in
    --docker-context) DOCKER_CONTEXT_NAME="${2:?--docker-context 需要参数}"; shift 2 ;;
    --php-image) PHP_IMAGE="${2:?--php-image 需要参数}"; shift 2 ;;
    --db)
      DB_KIND="${2:?--db 需要参数}"
      [[ "$DB_KIND" =~ ^(mysql|mariadb|tidb|oceanbase|postgresql|polardb|kingbase|highgo|opengauss|mogdb|gaussdb|vastbase)$ ]] || { echo "--db 不支持 ${DB_KIND}（见 --help）" >&2; exit 2; }
      shift 2 ;;
    --mysql-image) MYSQL_IMAGE="${2:?--mysql-image 需要参数}"; shift 2 ;;
    --postgres-image) POSTGRES_IMAGE="${2:?--postgres-image 需要参数}"; shift 2 ;;
    --redis-image) REDIS_IMAGE="${2:?--redis-image 需要参数}"; shift 2 ;;
    --nginx-image) NGINX_IMAGE="${2:?--nginx-image 需要参数}"; shift 2 ;;
    --server-env)
      entry="${2:?--server-env 需要参数}"
      case "$entry" in
        *$'\n'*|*$'\r'*) echo "--server-env 的值不能含换行：${entry%%=*}" >&2; exit 2 ;;
        YUDAO_DATABASE_URL=*|YUDAO_REDIS_URL=*|YUDAO_CAPTCHA_TYPE=*|YUDAO_LOG_LEVEL=*|YUDAO_TEST_*|YUDAO_GATEWAY_LISTEN=*|YUDAO_CHANNEL_*|YUDAO_SOCIAL_API_BASE_OVERRIDE=*)
          echo "--server-env 不允许覆盖：${entry%%=*}" >&2; exit 2 ;;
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
    --log-dir) LOG_BASE="${2:?--log-dir 需要参数}"; shift 2 ;;
    --integration) RUN_INTEGRATION=1; shift ;;
    --skip-http) SKIP_HTTP=1; shift ;;
    --file-storage) FILE_STORAGE=1; shift ;;
    --raw-import) PG_RAW_SEQUENCE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    -*) echo "未知参数：$1（见 --help）" >&2; exit 2 ;;
    *) MODULES+=("$1"); shift ;;
  esac
done
unset YUDAO_DATABASE_URL YUDAO_REDIS_URL YUDAO_TEST_DATABASE_URL YUDAO_TEST_REDIS_URL

log() { printf '[e2e-php] %s\n' "$*" >&2; }
fail() { log "失败：$*"; exit 1; }

docker_cmd() {
  env -u DOCKER_HOST -u DOCKER_CONTEXT -u DOCKER_TLS_VERIFY -u DOCKER_CERT_PATH -u DOCKER_CONFIG \
    docker --context "$DOCKER_CONTEXT_NAME" "$@"
}

rand_hex() { python3 -I -c 'import secrets, sys; print(secrets.token_hex(int(sys.argv[1])))' "$1"; }

http_status() {
  python3 -I - "$1" <<'PY'
import sys
import urllib.error
import urllib.request

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    with opener.open(sys.argv[1], timeout=3) as response:
        print(response.status)
except urllib.error.HTTPError as error:
    print(error.code)
except Exception:
    print("000")
PY
}

source "$REPO_ROOT/e2e/support/tidb.sh"
source "$REPO_ROOT/e2e/support/kingbase.sh"
source "$REPO_ROOT/e2e/support/compatible-db.sh"
if [[ "$DB_KIND" =~ ^(highgo|opengauss|oceanbase|mogdb|gaussdb|vastbase|polardb)$ ]]; then
  configure_compatible_db
elif [[ "$DB_KIND" == kingbase ]]; then
  INIT_SQL="$REPO_ROOT/sql/kingbase/ruoyi-vue-pro.sql"
  DB_IMAGE="$(kingbase_image)"
  DB_NETWORK_PORT=54321
  DB_SCHEME=postgres
elif [[ "$DB_KIND" == postgresql ]]; then
  INIT_SQL="$REPO_ROOT/sql/postgresql/ruoyi-vue-pro.sql"
  DB_IMAGE="$POSTGRES_IMAGE"
  DB_NETWORK_PORT=5432
  DB_SCHEME=postgres
else
  INIT_SQL="$REPO_ROOT/sql/mysql/ruoyi-vue-pro.sql"
  if [[ "$DB_KIND" == tidb ]]; then
    DB_IMAGE="pingcap/tidb:v8.5.8"
  elif [[ "$DB_KIND" == mariadb ]]; then
    DB_IMAGE="${MYSQL_IMAGE:-mariadb:11.4}"
  else
    DB_IMAGE="${MYSQL_IMAGE:-mysql:8.4}"
  fi
  DB_NETWORK_PORT=3306
  DB_SCHEME=mysql
fi
[[ -f "$INIT_SQL" ]] || fail "找不到初始化脚本 $INIT_SQL"
[[ -f "$PHP_DIR/vendor/autoload.php" ]] || fail "php/vendor 未安装，先运行 php/bin/dev composer install"
for tool in docker python3 openssl htpasswd; do
  command -v "$tool" >/dev/null || fail "找不到 $tool"
done
docker_cmd version --format '{{.Server.Version}}' >/dev/null 2>&1 || fail "Docker context $DOCKER_CONTEXT_NAME 不可用"
docker_cmd image inspect "$PHP_IMAGE" >/dev/null 2>&1 || fail "找不到镜像 ${PHP_IMAGE}（php/docker/php.Dockerfile）"

RUN_HEX="$(rand_hex 4)"
RUN_ID="$(date +%Y%m%d%H%M%S)-$RUN_HEX"
if [[ -z "$LOG_BASE" ]]; then
  LOG_BASE="$E2E_DIR/target/runs"
fi
mkdir -p "$LOG_BASE"
RUN_DIR="$(cd -- "$LOG_BASE" && pwd)/$RUN_ID"
NAME_PREFIX="yudao-family-e2e-php-$RUN_HEX"
NETWORK="$NAME_PREFIX"
RUN_LABEL="yudao-server-family.e2e-run=php-$RUN_ID"
DB_CONTAINER="$NAME_PREFIX-$DB_KIND"
CONTAINER_NAME="$DB_CONTAINER"
REDIS_CONTAINER="$NAME_PREFIX-redis"
FPM_BLOCK="$NAME_PREFIX-fpm-block"
FPM_CLICK="$NAME_PREFIX-fpm-click"
FPM_PICTURE="$NAME_PREFIX-fpm-picture"
GATEWAY_CONTAINER="$NAME_PREFIX-gateway"
SECOND_GATEWAY="$NAME_PREFIX-gateway-2"
SCHEDULER_CONTAINER="$NAME_PREFIX-scheduler"
SCHEDULERS=("$SCHEDULER_CONTAINER")
CLICK_GATEWAY="$GATEWAY_CONTAINER"
JOB_CLUSTER=false
for entry in "${SERVER_ENV[@]+"${SERVER_ENV[@]}"}"; do
  case "$entry" in YUDAO_JOB_CLUSTER_ENABLE=*) JOB_CLUSTER="${entry#*=}" ;; esac
done
if [[ "$JOB_CLUSTER" == true ]]; then
  SCHEDULERS+=("$NAME_PREFIX-scheduler-2")
  CLICK_GATEWAY="$SECOND_GATEWAY"
fi
NGINX_CONTAINER="$NAME_PREFIX-nginx"
MINIO_CONTAINER="$NAME_PREFIX-minio"
SFTP_CONTAINER="$NAME_PREFIX-sftp"
FTP_CONTAINER="$NAME_PREFIX-ftp"
# S3 虚拟主机风格：桶名.MinIO 容器名 要能在 FPM 里解析。用例建好桶后把 MinIO 以「桶名.容器名」为别名接入这个网络，
# FPM 启动后接入同一网络（storage_hosts.py）
VHOST_NETWORK="$NAME_PREFIX-s3vhost"
VHOST_NETWORK_CREATED=0
DB_NAME="yudao_e2e_$(rand_hex 4)"
DB_USER="e2e_$(rand_hex 4)"
configure_db_client
REDIS_PASSWORD="$(rand_hex 16)"
NETWORK_CREATED=0
SUCCEEDED=0
SOCIAL_FAKE_PID=""
SOCIAL_FAKE_URL=""
SOCIAL_FAKE_SERVER_BASE=""

mkdir -p "$RUN_DIR"
chmod 700 "$RUN_DIR"
DB_ENV_FILE="$RUN_DIR/db.env"
FPM_ENV_FILE="$RUN_DIR/fpm.env"
# 本地磁盘（LOCAL）文件存储：本轮专用目录，以同一路径读写挂载进三个 FPM 容器，用例在宿主机上核对落盘结果
LOCAL_FILE_DIR="$RUN_DIR/local-files"
LOCAL_FILE_SERVER_DIR="/var/yudao-e2e-files"
mkdir -p "$LOCAL_FILE_DIR"
chmod 777 "$LOCAL_FILE_DIR"
REDIS_CONF="$RUN_DIR/redis.conf"
NGINX_CONF="$RUN_DIR/nginx.conf"
(
  umask 022
  printf 'requirepass %s\nsave ""\nappendonly no\n' "$REDIS_PASSWORD" >"$REDIS_CONF"
  sed -e "s/__FPM_BLOCK__/$FPM_BLOCK/" -e "s/__FPM_CLICK__/$FPM_CLICK/" -e "s/__FPM_PICTURE__/$FPM_PICTURE/" \
    -e "s/__GATEWAY__/$GATEWAY_CONTAINER/" -e "s/__CLICK_GATEWAY__/$CLICK_GATEWAY/" \
    "$E2E_DIR/nginx.conf.template" >"$NGINX_CONF"
)
(
  umask 077
  if [[ "$DB_KIND" == postgresql ]]; then
    {
      echo "POSTGRES_DB=$DB_NAME"
      echo "POSTGRES_USER=$DB_USER"
      echo "POSTGRES_PASSWORD=$DB_PASSWORD"
    } >"$DB_ENV_FILE"
  elif [[ "$DB_KIND" == mariadb || "$DB_KIND" == mysql ]]; then
    {
      echo "MYSQL_ROOT_PASSWORD=$(rand_hex 16)"
      echo "MYSQL_DATABASE=$DB_NAME"
      echo "MYSQL_USER=$DB_USER"
      echo "MYSQL_PASSWORD=$DB_PASSWORD"
    } >"$DB_ENV_FILE"
  fi
  # 连接串只经 env-file 进入 FPM 容器，不出现在命令行
  {
    echo "YUDAO_DATABASE_URL=$DB_SCHEME://$DB_URL_USER:$DB_PASSWORD@$DB_CONTAINER:$DB_NETWORK_PORT/$DB_NAME"
    echo "YUDAO_REDIS_URL=redis://:$REDIS_PASSWORD@$REDIS_CONTAINER:6379/0"
    echo "YUDAO_LOG_LEVEL=$SERVER_LOG_LEVEL"
    echo "YUDAO_CHANNEL_HOST=$GATEWAY_CONTAINER"
    echo "YUDAO_CHANNEL_PORT=2206"
    for entry in "${SERVER_ENV[@]+"${SERVER_ENV[@]}"}"; do
      echo "$entry"
    done
  } >"$FPM_ENV_FILE"
)
# 容器内的 www-data 需要读取 env-file 以外的挂载文件
chmod 644 "$REDIS_CONF" "$NGINX_CONF"

ALL_CONTAINERS=("$NAME_PREFIX-phpunit" "$NGINX_CONTAINER" "${SCHEDULERS[@]}" "$GATEWAY_CONTAINER" "$SECOND_GATEWAY" "$FPM_BLOCK" "$FPM_CLICK" "$FPM_PICTURE"
  "$REDIS_CONTAINER" "$DB_CONTAINER" "$MINIO_CONTAINER" "$SFTP_CONTAINER" "$FTP_CONTAINER")

cleanup() {
  local status=$?
  trap - EXIT INT TERM
  if [[ $SUCCEEDED -ne 1 && $status -eq 0 ]]; then
    status=1
  fi
  local name id
  if [[ -n "$SOCIAL_FAKE_PID" ]]; then
    kill "$SOCIAL_FAKE_PID" 2>/dev/null || true
    wait "$SOCIAL_FAKE_PID" 2>/dev/null || true
  fi
  if [[ "$DB_KIND" == tidb ]]; then cleanup_tidb_client; fi
  for name in "${ALL_CONTAINERS[@]}"; do
    id="$(docker_cmd ps -aq --filter "name=^/${name}$" --filter "label=$RUN_LABEL" 2>/dev/null || true)"
    [[ -n "$id" ]] || continue
    docker_cmd logs "$id" >"$RUN_DIR/${name#"$NAME_PREFIX"-}.log" 2>&1 || true
    if docker_cmd rm -f -v "$id" >/dev/null; then
      log "已删除容器 $name"
    else
      log "警告：删除容器 $name 失败，请手动处理"
    fi
  done
  if [[ $VHOST_NETWORK_CREATED -eq 1 ]]; then
    docker_cmd network rm "$VHOST_NETWORK" >/dev/null 2>&1 && log "已删除网络 $VHOST_NETWORK" \
      || log "警告：删除网络 $VHOST_NETWORK 失败，请手动处理"
  fi
  if [[ $NETWORK_CREATED -eq 1 ]]; then
    docker_cmd network rm "$NETWORK" >/dev/null 2>&1 && log "已删除网络 $NETWORK" \
      || log "警告：删除网络 $NETWORK 失败，请手动处理"
  fi
  rm -f "$DB_ENV_FILE" "$FPM_ENV_FILE" "$REDIS_CONF" "$RUN_DIR/integration.env" "$RUN_DIR/storage-minio.env" \
    "$RUN_DIR/storage-ftp.env" "$RUN_DIR/sftp-users.conf" "$RUN_DIR/social-fake.port"
  rm -rf "$LOCAL_FILE_DIR" || log "警告：删除本地文件存储目录 $LOCAL_FILE_DIR 失败，请手动处理"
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

log "run-id=$RUN_ID docker-context=$DOCKER_CONTEXT_NAME php=$PHP_IMAGE db=$DB_IMAGE redis=$REDIS_IMAGE nginx=$NGINX_IMAGE"

docker_cmd network create --label "$RUN_LABEL" "$NETWORK" >/dev/null
NETWORK_CREATED=1

if [[ -n "$DB_STARTER" ]]; then
  "$DB_STARTER" --network "$NETWORK"
  DB_ID="$CONTAINER_ID"
elif [[ "$DB_KIND" == kingbase ]]; then
  start_kingbase --network "$NETWORK"
  DB_ID="$CONTAINER_ID"
elif [[ "$DB_KIND" == tidb ]]; then
  start_tidb --network "$NETWORK"
  DB_ID="$CONTAINER_ID"
elif [[ "$DB_KIND" == postgresql ]]; then
  DB_ID="$(docker_cmd run -d --name "$DB_CONTAINER" --label "$RUN_LABEL" --network "$NETWORK" \
    --env-file "$DB_ENV_FILE" \
    -v "$INIT_SQL:/docker-entrypoint-initdb.d/ruoyi-vue-pro.sql:ro" \
    "$DB_IMAGE")"
else
  # 本轮专用库：集成测试用触发器固定并发顺序（FileServiceTest），普通账号建触发器需要 log_bin_trust_function_creators
  DB_ID="$(docker_cmd run -d --name "$DB_CONTAINER" --label "$RUN_LABEL" --network "$NETWORK" \
    --env-file "$DB_ENV_FILE" \
    -v "$INIT_SQL:/docker-entrypoint-initdb.d/ruoyi-vue-pro.sql:ro" \
    "$DB_IMAGE" --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci --log-bin-trust-function-creators=1)"
fi
log "数据库容器 $DB_CONTAINER 已创建，等待初始化"

REDIS_ID="$(docker_cmd run -d --name "$REDIS_CONTAINER" --label "$RUN_LABEL" --network "$NETWORK" \
  -v "$REDIS_CONF:/usr/local/etc/redis/redis.conf:ro" \
  "$REDIS_IMAGE" redis-server /usr/local/etc/redis/redis.conf)"

db_query() {
  if [[ "$DB_SCHEME" == postgres ]]; then
    (export PGPASSWORD="$DB_PASSWORD"; docker_cmd exec -e PGPASSWORD "$DB_ID" \
      psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -At -v ON_ERROR_STOP=1 -c "$1")
  else
    (export MYSQL_PWD="$DB_PASSWORD"; docker_cmd exec -e MYSQL_PWD "${TIDB_CLIENT_ID:-$DB_ID}" \
      "$MYSQL_CLIENT" --protocol=TCP -h127.0.0.1 -u"$DB_USER" -N -e "$1" "$DB_NAME")
  fi
}

deadline=$((SECONDS + DB_TIMEOUT_SECONDS))
until db_query "SELECT COUNT(*) FROM system_tenant" >/dev/null 2>&1; do
  if [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$DB_ID" 2>/dev/null)" != "true" ]]; then
    docker_cmd logs --tail 30 "$DB_ID" >&2 || true
    fail "数据库容器已退出"
  fi
  (( SECONDS < deadline )) || fail "数据库在 ${DB_TIMEOUT_SECONDS} 秒内没有就绪"
  sleep 1
done
if [[ "$DB_SCHEME" == postgres ]]; then
  DB_VERSION="$(db_query 'SELECT version()')"
else
  DB_VERSION="$DB_KIND $(db_query 'SELECT VERSION()')"
fi
log "$DB_VERSION 已就绪"
# 原样 PostgreSQL 脚本的 system_tenant_seq 从 167 开始，而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」
# 角色，经接口新建的租户落到这些编号上会报 1_002_002_001（Java 同样如此，属于部署前提）。按部署步骤执行
# php/deploy/postgresql-after-import.sql 校准（只前移，根 SQL 不改，php/AGENTS.md 第 13 节）；--raw-import 时不执行，
# 保留原样导入的序列（test_php_pg_sequence 的原样一轮）。
if [[ "$DB_SCHEME" == postgres ]]; then
  if [[ $PG_RAW_SEQUENCE -eq 1 ]]; then
    log "保留原样导入的序列（--raw-import）：system_tenant_seq $(db_query 'SELECT last_value, is_called FROM system_tenant_seq')"
  elif [[ "$DB_KIND" == opengauss ]]; then
    opengauss_after_import db_query
  else
    (export PGPASSWORD="$DB_PASSWORD"; docker_cmd exec -i -e PGPASSWORD "$DB_ID" \
      psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -v ON_ERROR_STOP=1 -q \
      <"$PHP_DIR/deploy/postgresql-after-import.sql") >"$RUN_DIR/pg-after-import.log" 2>&1 \
      || { cat "$RUN_DIR/pg-after-import.log" >&2; fail "执行 php/deploy/postgresql-after-import.sql 失败"; }
    log "已按 php/deploy/postgresql-after-import.sql 校准序列：$(grep -o 'system_tenant_seq next=[0-9]* used=[0-9]*' "$RUN_DIR/pg-after-import.log")"
  fi
fi

deadline=$((SECONDS + 30))
until [[ "$( (export REDISCLI_AUTH="$REDIS_PASSWORD"; docker_cmd exec -e REDISCLI_AUTH "$REDIS_ID" redis-cli ping) 2>/dev/null)" == "PONG" ]]; do
  (( SECONDS < deadline )) || fail "Redis 在 30 秒内没有就绪"
  sleep 0.5
done
REDIS_VERSION="$( (export REDISCLI_AUTH="$REDIS_PASSWORD"; docker_cmd exec -e REDISCLI_AUTH "$REDIS_ID" redis-cli info server) | sed -n 's/^redis_version:\(.*\)\r*$/\1/p' | tr -d '\r')"
log "Redis $REDIS_VERSION 已就绪"

INTEGRATION_SUMMARY=""
if [[ $RUN_INTEGRATION -eq 1 ]]; then
  # 集成套件只拿 YUDAO_TEST_* 两个连接串（经 env-file），代码只读挂载，PHPUnit 不写结果缓存
  INTEGRATION_ENV_FILE="$RUN_DIR/integration.env"
  (
    umask 077
    {
      echo "YUDAO_TEST_DATABASE_URL=$DB_SCHEME://$DB_URL_USER:$DB_PASSWORD@$DB_CONTAINER:$DB_NETWORK_PORT/$DB_NAME"
      echo "YUDAO_TEST_REDIS_URL=redis://:$REDIS_PASSWORD@$REDIS_CONTAINER:6379/1"
    } >"$INTEGRATION_ENV_FILE"
  )
  set +e
  docker_cmd run --rm --name "$NAME_PREFIX-phpunit" --label "$RUN_LABEL" --network "$NETWORK" \
    --env-file "$INTEGRATION_ENV_FILE" -v "$PHP_DIR:/app:ro" -w /app --tmpfs /tmp:rw,mode=1777 \
    "$PHP_IMAGE" php vendor/bin/phpunit --testsuite integration --do-not-cache-result --colors=never --display-skipped \
    >"$RUN_DIR/phpunit-integration.log" 2>&1 </dev/null
  INTEGRATION_STATUS=$?
  set -e
  rm -f "$INTEGRATION_ENV_FILE"
  cat "$RUN_DIR/phpunit-integration.log" >&2
  [[ $INTEGRATION_STATUS -eq 0 ]] || fail "集成套件未通过（见 $RUN_DIR/phpunit-integration.log）"
  # 有跳过时 PHPUnit 只打印「OK, but some tests were skipped!」与 Tests: 行；跳过原因见 --display-skipped 的输出
  INTEGRATION_SUMMARY="$(grep -E '^(OK \(|Tests: )' "$RUN_DIR/phpunit-integration.log" | tail -n 1 || true)"
  log "集成套件通过：${INTEGRATION_SUMMARY}"
fi
if [[ $SKIP_HTTP -eq 1 ]]; then
  SUCCEEDED=1
  log "跳过 HTTP 用例（${DB_VERSION}，Redis ${REDIS_VERSION}）"
  exit 0
fi
source "$REPO_ROOT/e2e/support/job-fixture.sh"
seed_startup_job db_query "$DB_KIND" ${MODULES[@]+"${MODULES[@]}"}

# 文件存储（--file-storage）：本轮网络里的 MinIO、SFTP、FTP。服务用容器名访问；用例进程用映射到 127.0.0.1 的端口
FILE_STORAGE_ENV=()
source "$REPO_ROOT/e2e/support/ftp-ports.sh"
mapped_port() { docker_cmd port "$1" "$2" | sed -n 's/^127\.0\.0\.1://p' | head -n 1; }
wait_tcp() {
  python3 -I - "$1" <<'PY'
import socket
import sys
socket.create_connection(("127.0.0.1", int(sys.argv[1])), 2).close()
PY
}
start_file_storage() {
  local minio_user minio_pass sftp_pass ftp_pass sftp_id minio_port sftp_port ftp_port pasv_min pasv_max port
  minio_user="ak$(rand_hex 4)"; minio_pass="$(rand_hex 16)"; sftp_pass="$(rand_hex 12)"; ftp_pass="$(rand_hex 12)"
  (
    umask 077
    # MINIO_DOMAIN：Host 为「桶名.容器名」时按虚拟主机风格解析（Host 为容器名本身时仍是路径风格）
    printf 'MINIO_ROOT_USER=%s\nMINIO_ROOT_PASSWORD=%s\nMINIO_DOMAIN=%s\n' "$minio_user" "$minio_pass" "$MINIO_CONTAINER" \
      >"$RUN_DIR/storage-minio.env"
    printf 'sftpuser:%s:::upload\n' "$sftp_pass" >"$RUN_DIR/sftp-users.conf"
  )
  chmod 644 "$RUN_DIR/sftp-users.conf"
  docker_cmd network create --label "$RUN_LABEL" "$VHOST_NETWORK" >/dev/null
  VHOST_NETWORK_CREATED=1
  docker_cmd run -d --name "$MINIO_CONTAINER" --label "$RUN_LABEL" --network "$NETWORK" \
    --env-file "$RUN_DIR/storage-minio.env" -p 127.0.0.1::9000 "$MINIO_IMAGE" server /data >/dev/null
  # SFTP：用户 sftpuser，chroot 后可写目录是 /upload（容器里的 /home/sftpuser/upload）
  # （映射端口只用于等待就绪）
  sftp_id="$(docker_cmd run -d --name "$SFTP_CONTAINER" --label "$RUN_LABEL" --network "$NETWORK" \
    -v "$RUN_DIR/sftp-users.conf:/etc/sftp/users.conf:ro" -p 127.0.0.1::22 "$SFTP_IMAGE")"
  # FTP：被动端口与宿主同号映射、应答地址 127.0.0.1（宿主机上的 ftplib 用）；服务不用应答里的地址，连容器名
  read -r ftp_port pasv_min pasv_max <<<"$(ftp_ports)"
  (
    umask 077
    printf 'USERS=ftpuser|%s\nADDRESS=127.0.0.1\nMIN_PORT=%s\nMAX_PORT=%s\n' "$ftp_pass" "$pasv_min" "$pasv_max" \
      >"$RUN_DIR/storage-ftp.env"
  )
  docker_cmd run -d --name "$FTP_CONTAINER" --label "$RUN_LABEL" --network "$NETWORK" \
    --env-file "$RUN_DIR/storage-ftp.env" -p "127.0.0.1:$ftp_port:21" \
    -p "127.0.0.1:$pasv_min-$pasv_max:$pasv_min-$pasv_max" "$FTP_IMAGE" >/dev/null
  minio_port="$(mapped_port "$MINIO_CONTAINER" 9000/tcp)"; sftp_port="$(mapped_port "$sftp_id" 22/tcp)"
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
  # 端口可连后 sshd、vsftpd 还要几秒完成初始化（建用户）
  sleep 3
  FILE_STORAGE_ENV=(
    E2E_FILE_S3_ENDPOINT="http://$MINIO_CONTAINER:9000"
    E2E_FILE_S3_ACCESS_KEY="$minio_user" E2E_FILE_S3_SECRET_KEY="$minio_pass"
    E2E_FILE_S3_VHOST_ENDPOINT="http://$MINIO_CONTAINER:9000" E2E_FILE_S3_VHOST_NETWORK="$VHOST_NETWORK"
    E2E_FILE_S3_CONTAINER="$MINIO_CONTAINER"
    E2E_FILE_SFTP_HOST="$SFTP_CONTAINER" E2E_FILE_SFTP_PORT=22 E2E_FILE_SFTP_USER=sftpuser
    E2E_FILE_SFTP_PASSWORD="$sftp_pass" E2E_FILE_SFTP_BASE_PATH=/upload
    E2E_FILE_SFTP_CONTAINER="$sftp_id" E2E_FILE_SFTP_CONTAINER_ROOT=/home/sftpuser
    E2E_FILE_FTP_HOST="$FTP_CONTAINER" E2E_FILE_FTP_PORT=21 E2E_FILE_FTP_USER=ftpuser
    E2E_FILE_FTP_PASSWORD="$ftp_pass" E2E_FILE_FTP_BASE_PATH=/ftp/ftpuser/e2e-abs E2E_FILE_FTP_RELATIVE_BASE_PATH=e2e-rel
    E2E_FILE_HOST_MAP="$MINIO_CONTAINER:9000=127.0.0.1:$minio_port $FTP_CONTAINER:21=127.0.0.1:$ftp_port"
  )
  log "文件存储容器已就绪：MinIO ${MINIO_CONTAINER}:9000（宿主 ${minio_port}），SFTP ${SFTP_CONTAINER}:22，" \
    "FTP ${FTP_CONTAINER}:21（宿主 ${ftp_port}，被动 ${pasv_min}-${pasv_max}）"
}
if [[ $FILE_STORAGE -eq 1 ]]; then
  log "文件存储镜像：${MINIO_IMAGE}、${SFTP_IMAGE}、${FTP_IMAGE}"
  start_file_storage
fi

# 社交平台替身（只绑宿主 127.0.0.1 随机端口）：FPM 容器经 host.docker.internal 访问，
# 服务经 YUDAO_SOCIAL_API_BASE_OVERRIDE 把平台请求改发到这里（Host 头保留平台域名），不访问真实平台
SOCIAL_FAKE_PORT_FILE="$RUN_DIR/social-fake.port"
python3 -I -B "$REPO_ROOT/e2e/support/social_fake.py" "$SOCIAL_FAKE_PORT_FILE" </dev/null >"$RUN_DIR/social-fake.log" 2>&1 &
SOCIAL_FAKE_PID=$!
deadline=$((SECONDS + 10))
until [[ -s "$SOCIAL_FAKE_PORT_FILE" ]]; do
  (( SECONDS < deadline )) || fail "社交平台替身在 10 秒内没有就绪"
  sleep 0.2
done
SOCIAL_FAKE_URL="http://127.0.0.1:$(cat "$SOCIAL_FAKE_PORT_FILE")"
SOCIAL_FAKE_SERVER_BASE="http://host.docker.internal:$(cat "$SOCIAL_FAKE_PORT_FILE")"
echo "YUDAO_SOCIAL_API_BASE_OVERRIDE=$SOCIAL_FAKE_SERVER_BASE" >>"$FPM_ENV_FILE"
log "社交平台替身 ${SOCIAL_FAKE_URL}（服务侧 ${SOCIAL_FAKE_SERVER_BASE}）"

start_fpm() {
  docker_cmd run -d --name "$1" --label "$RUN_LABEL" --network "$NETWORK" \
    --env-file "$FPM_ENV_FILE" -e "YUDAO_CAPTCHA_TYPE=$2" -e "YUDAO_CHANNEL_HOST=${3:-$GATEWAY_CONTAINER}" \
    -v "$PHP_DIR:/app:ro" -v "$LOCAL_FILE_DIR:$LOCAL_FILE_SERVER_DIR" --tmpfs /tmp:rw,mode=1777 \
    -v "$PHP_DIR/docker/php.ini:/usr/local/etc/php/conf.d/zz-yudao.ini:ro" \
    "$PHP_IMAGE" >/dev/null
}
start_fpm "$FPM_BLOCK" blockPuzzle
start_fpm "$FPM_CLICK" clickWord "$CLICK_GATEWAY"
start_fpm "$FPM_PICTURE" pictureWord
if [[ $FILE_STORAGE -eq 1 ]]; then
  for name in "$FPM_BLOCK" "$FPM_CLICK" "$FPM_PICTURE"; do
    docker_cmd network connect "$VHOST_NETWORK" "$name"
  done
fi
# 网关：Channel 服务与网关 Worker 都只在本轮网络内监听，不映射到宿主机；以 www-data 运行
docker_cmd run -d --name "$GATEWAY_CONTAINER" --label "$RUN_LABEL" --network "$NETWORK" \
  --env-file "$FPM_ENV_FILE" -e YUDAO_GATEWAY_LISTEN=0.0.0.0:9502 -e YUDAO_CHANNEL_LISTEN_HOST=0.0.0.0 \
  -v "$PHP_DIR:/app:ro" -w /app --tmpfs /tmp:rw,mode=1777 --user www-data \
  "$PHP_IMAGE" php think yudao:gateway >/dev/null
# 集群调度开启时，第二个 FPM、网关及调度进程使用独立 Channel。
SECOND_URL=""
if [[ "$JOB_CLUSTER" == true || ( -z "${E2E_NATIVE:-}" && ( -z "${E2E_ONLY:-}" || "${E2E_ONLY:-}" == *test_push_cluster* ) ) ]]; then
  docker_cmd run -d --name "$SECOND_GATEWAY" --label "$RUN_LABEL" --network "$NETWORK" \
    -p 127.0.0.1::9502 --env-file "$FPM_ENV_FILE" -e "YUDAO_CHANNEL_HOST=$SECOND_GATEWAY" \
    -e YUDAO_GATEWAY_LISTEN=0.0.0.0:9502 -e YUDAO_CHANNEL_LISTEN_HOST=0.0.0.0 \
    -v "$PHP_DIR:/app:ro" -w /app --tmpfs /tmp:rw,mode=1777 --user www-data \
    "$PHP_IMAGE" php think yudao:gateway >/dev/null
  second_port="$(docker_cmd port "$SECOND_GATEWAY" 9502/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  [[ -n "$second_port" ]] || fail "第二个推送网关没有映射端口"
  SECOND_URL="http://127.0.0.1:$second_port"
  deadline=$((SECONDS + SERVER_TIMEOUT_SECONDS))
  until [[ "$(http_status "$SECOND_URL/infra/ws")" == 200 ]]; do
    (( SECONDS < deadline )) || fail "第二个推送网关未就绪"
    sleep 0.5
  done
fi


# 调度进程：时钟、对账、Channel 控制命令；处理器在它拉起的执行进程（php think yudao:job-run）里运行。连本轮 MySQL 与网关里
# 的 Channel 服务，不监听端口。对账间隔默认 250ms（服务默认 1 秒），--server-env YUDAO_JOB_RECONCILE_INTERVAL=… 可改；
# docker stop 等 30 秒：调度进程停止时最多等执行进程 10 + 3 秒（php/AGENTS.md 第 9 节）
JOB_RECONCILE_INTERVAL="250ms"
for entry in "${SERVER_ENV[@]+"${SERVER_ENV[@]}"}"; do
  case "$entry" in YUDAO_JOB_RECONCILE_INTERVAL=*) JOB_RECONCILE_INTERVAL="${entry#YUDAO_JOB_RECONCILE_INTERVAL=}" ;; esac
done
for scheduler in "${SCHEDULERS[@]}"; do
  channel="$GATEWAY_CONTAINER"
  if [[ "$scheduler" != "$SCHEDULER_CONTAINER" ]]; then channel="$SECOND_GATEWAY"; fi
  docker_cmd run -d --name "$scheduler" --label "$RUN_LABEL" --network "$NETWORK" \
    --env-file "$FPM_ENV_FILE" -e "YUDAO_JOB_RECONCILE_INTERVAL=$JOB_RECONCILE_INTERVAL" -e "YUDAO_CHANNEL_HOST=$channel" \
    -v "$PHP_DIR:/app:ro" -w /app --tmpfs /tmp:rw,mode=1777 --user www-data --stop-timeout 30 \
    "$PHP_IMAGE" php think yudao:job >/dev/null
done

NGINX_ID="$(docker_cmd run -d --name "$NGINX_CONTAINER" --label "$RUN_LABEL" --network "$NETWORK" \
  -p 127.0.0.1::8081 -p 127.0.0.1::8082 -p 127.0.0.1::8083 \
  -v "$NGINX_CONF:/etc/nginx/nginx.conf:ro" \
  "$NGINX_IMAGE")"
host_port() { docker_cmd port "$NGINX_ID" "$1/tcp" | sed -n 's/^127\.0\.0\.1://p' | head -n 1; }
BASE_URL="http://127.0.0.1:$(host_port 8081)"
BASE_URL_CLICK_WORD="http://127.0.0.1:$(host_port 8082)"
BASE_URL_PICTURE_WORD="http://127.0.0.1:$(host_port 8083)"

if [[ "$JOB_CLUSTER" == true ]]; then SECOND_URL="$BASE_URL_CLICK_WORD"; fi
for url in "$BASE_URL" "$BASE_URL_CLICK_WORD" "$BASE_URL_PICTURE_WORD"; do
  deadline=$((SECONDS + SERVER_TIMEOUT_SECONDS))
  until [[ "$(http_status "$url/admin-api/system/tenant/get-id-by-name?name=")" == "200" ]]; do
    if (( SECONDS >= deadline )); then
      for name in "$FPM_BLOCK" "$FPM_CLICK" "$FPM_PICTURE" "$NGINX_CONTAINER"; do
        docker_cmd logs --tail 20 "$name" >&2 || true
      done
      fail "$url 在 ${SERVER_TIMEOUT_SECONDS} 秒内没有就绪"
    fi
    sleep 0.5
  done
  log "服务就绪 $url"
done
# 网关就绪：未登录的 /infra/ws 握手由网关返回 200（网关没起来时 nginx 返回 502）
deadline=$((SECONDS + SERVER_TIMEOUT_SECONDS))
until [[ "$(http_status "$BASE_URL/infra/ws")" == "200" ]]; do
  if (( SECONDS >= deadline )); then
    docker_cmd logs --tail 30 "$GATEWAY_CONTAINER" >&2 || true
    fail "推送网关在 ${SERVER_TIMEOUT_SECONDS} 秒内没有就绪"
  fi
  sleep 0.5
done
log "推送网关就绪 $BASE_URL/infra/ws"
# 调度进程就绪：已连上 Channel、订阅了控制频道（启动日志里有这一行；调度进程没起来时手动触发与同步按系统异常失败）
for scheduler in "${SCHEDULERS[@]}"; do
  deadline=$((SECONDS + SERVER_TIMEOUT_SECONDS))
  until [[ "$(docker_cmd logs "$scheduler" 2>&1)" == *'控制频道已订阅'* ]]; do
    if [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$scheduler" 2>/dev/null)" != "true" ]]; then
      docker_cmd logs --tail 30 "$scheduler" >&2 || true
      fail "调度进程容器已退出"
    fi
    if (( SECONDS >= deadline )); then
      docker_cmd logs --tail 30 "$scheduler" >&2 || true
      fail "调度进程在 ${SERVER_TIMEOUT_SECONDS} 秒内没有就绪"
    fi
    sleep 0.5
  done
  log "调度进程就绪（容器 ${scheduler}，对账间隔 ${JOB_RECONCILE_INTERVAL}）"
done

SERVER_ENV_LINES=""
if [[ ${#SERVER_ENV[@]} -gt 0 ]]; then
  SERVER_ENV_LINES="$(printf '%s\n' "${SERVER_ENV[@]}")"
fi

set +e
(
  cd -- "$E2E_DIR"
  env -i PATH="$PATH" HOME="$HOME" LANG="${LANG:-C.UTF-8}" \
    E2E_BASE_URL="$BASE_URL" \
    E2E_BASE_URL_2="$SECOND_URL" \
    E2E_BASE_URL_CLICK_WORD="$BASE_URL_CLICK_WORD" \
    E2E_BASE_URL_PICTURE_WORD="$BASE_URL_PICTURE_WORD" \
    E2E_DOCKER_CONTEXT="$DOCKER_CONTEXT_NAME" \
    E2E_DB_KIND="$DB_KIND" \
    E2E_DB_CONTAINER="${TIDB_CLIENT_ID:-$DB_ID}" \
    E2E_DB_PORT="$DB_NETWORK_PORT" \
    E2E_DB_SERVER_HOST="$DB_CONTAINER" \
    E2E_DB_NAME="$DB_NAME" \
    E2E_DB_USER="$DB_USER" \
    E2E_DB_PASSWORD="$DB_PASSWORD" \
    E2E_REDIS_CONTAINER="$REDIS_ID" \
    E2E_REDIS_PASSWORD="$REDIS_PASSWORD" \
    E2E_SERVER_ENV="$SERVER_ENV_LINES" \
    E2E_SERVER_ENV_COUNT="${#SERVER_ENV[@]}" \
    E2E_REQUEST_BUFFERED=1 \
    E2E_LOCAL_FILE_HOST_DIR="$LOCAL_FILE_DIR" \
    E2E_LOCAL_FILE_SERVER_DIR="$LOCAL_FILE_SERVER_DIR" \
    E2E_SOCIAL_FAKE_URL="$SOCIAL_FAKE_URL" \
    E2E_MAIL_SMTP_HOST=host.docker.internal \
    E2E_JOB_SCHEDULER_CONTAINER="$SCHEDULER_CONTAINER" \
    E2E_RAW_IMPORT="$PG_RAW_SEQUENCE" \
    E2E_JOB_RECONCILE_INTERVAL="$JOB_RECONCILE_INTERVAL" \
    "${FILE_STORAGE_ENV[@]+"${FILE_STORAGE_ENV[@]}"}" \
    E2E_NATIVE="${E2E_NATIVE:-}" E2E_ONLY="${E2E_ONLY:-}" python3 -I -B "$REPO_ROOT/e2e/run_tests.py" php ${MODULES[@]+"${MODULES[@]}"}
) 2>&1 | tee "$RUN_DIR/unittest.log" >&2
TEST_STATUS=${PIPESTATUS[0]}
set -e
[[ $TEST_STATUS -eq 0 ]] || fail "用例未全部通过（见 $RUN_DIR/unittest.log）"

SUCCEEDED=1
log "全部用例通过（${DB_VERSION}，Redis ${REDIS_VERSION}，模块：${MODULES[*]:-全部公共用例}）"
