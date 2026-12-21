#!/usr/bin/env bash
# 本轮专用的数据库与 Redis 容器（供 integration-test.sh 与 e2e/dotnet/run.sh 引用，不单独执行）。
#
# testdb_start <运行目录> <标签前缀>：在 Docker context（默认 desktop-linux，忽略 DOCKER_HOST 等变量）新建数据库
#   （TESTDB_DB_KIND=mysql 时 mysql:8.4，postgresql 时 postgres:17-alpine）与 redis:7-alpine，库名、账号、密码随机生成，
#   只绑定 127.0.0.1 的随机端口，用仓库根 sql/ 对应脚本初始化；
#   PostgreSQL 导入后执行 postgresql-after-import.sql，把 system_tenant_seq 推过已用的最大租户编号、访问令牌序列推过两张令牌表的
#   最大编号（见 dotnet/AGENTS.md 第 13 节）；文件读取失败或为空、序列核对结果为空或不满足时明确失败，正常初始化后复跑一次并要求
#   核对行不变（testdb_pg_after_import，自测见 testdb-selftest.sh）。就绪后设置
#   TESTDB_DATABASE_URL、TESTDB_REDIS_URL、TESTDB_DB_*、TESTDB_REDIS_* 与 TESTDB_DB_VERSION（同时写 TESTDB_MYSQL_VERSION，
#   兼容旧引用）、TESTDB_REDIS_VERSION。
# testdb_stop：按本轮唯一的名称与标签删除这两个容器及匿名卷，不碰其它容器。
# 环境变量：TESTDB_DB_KIND（mysql 默认、mariadb、tidb、oceanbase、postgresql、kingbase、highgo、opengauss）、TESTDB_DOCKER_CONTEXT、TESTDB_MYSQL_IMAGE、TESTDB_POSTGRES_IMAGE、
#   TESTDB_REDIS_IMAGE、TESTDB_DB_TIMEOUT（秒，默认 240）。

TESTDB_SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TESTDB_REPO_ROOT="$(cd -- "$TESTDB_SCRIPT_DIR/../.." && pwd)"
TESTDB_DOCKER_CONTEXT="${TESTDB_DOCKER_CONTEXT:-desktop-linux}"
TESTDB_DB_KIND="${TESTDB_DB_KIND:-mysql}"
if [[ "$TESTDB_DB_KIND" == mariadb ]]; then
  TESTDB_MYSQL_IMAGE="${TESTDB_MYSQL_IMAGE:-mariadb:11.4}"
else
  TESTDB_MYSQL_IMAGE="${TESTDB_MYSQL_IMAGE:-mysql:8.4}"
fi
TESTDB_POSTGRES_IMAGE="${TESTDB_POSTGRES_IMAGE:-postgres:17-alpine}"
TESTDB_REDIS_IMAGE="${TESTDB_REDIS_IMAGE:-redis:7-alpine}"
TESTDB_DB_TIMEOUT="${TESTDB_DB_TIMEOUT:-240}"
TESTDB_DB_CONTAINER_ID=""
TESTDB_REDIS_CONTAINER_ID=""
TESTDB_DB_CONTAINER_NAME=""
TESTDB_REDIS_CONTAINER_NAME=""
TESTDB_LABEL=""
TESTDB_RUN_DIR=""

testdb_log() { printf '[testdb] %s\n' "$*" >&2; }

testdb_docker() {
  env -u DOCKER_HOST -u DOCKER_CONTEXT -u DOCKER_TLS_VERIFY -u DOCKER_CERT_PATH -u DOCKER_CONFIG \
    docker --context "$TESTDB_DOCKER_CONTEXT" "$@"
}

testdb_rand_hex() { python3 -I -c 'import secrets, sys; print(secrets.token_hex(int(sys.argv[1])))' "$1"; }

# 与 E2E 公用夹具采用同一 Docker context，独立集成测试也能调用。
docker_cmd() { testdb_docker "$@"; }
rand_hex() { testdb_rand_hex "$@"; }
if [[ "$TESTDB_DB_KIND" =~ ^(kingbase|tidb|oceanbase|highgo|opengauss)$ ]]; then
  declare -F log >/dev/null || log() { testdb_log "$@"; }
  declare -F fail >/dev/null || fail() { testdb_log "$@"; exit 1; }
  if [[ "$TESTDB_DB_KIND" == kingbase || "$TESTDB_DB_KIND" == tidb ]]; then
    source "$TESTDB_REPO_ROOT/e2e/support/$TESTDB_DB_KIND.sh"
  else
    source "$TESTDB_REPO_ROOT/e2e/support/compatible-db.sh"
  fi
fi
TIDB_CLIENT_ID=""

testdb_db_query() {
  if [[ "$TESTDB_DB_KIND" =~ ^(postgresql|kingbase|highgo|opengauss)$ ]]; then
    (export PGPASSWORD="$TESTDB_DB_PASSWORD"; testdb_docker exec -e PGPASSWORD "$TESTDB_DB_CONTAINER_ID" \
      psql -X -h 127.0.0.1 -U "$TESTDB_DB_USER" -d "$TESTDB_DB_NAME" -At -v ON_ERROR_STOP=1 -c "$1")
  else
    local client=mysql
    if [[ "$TESTDB_DB_KIND" == mariadb ]]; then client=mariadb; fi
    (export MYSQL_PWD="$TESTDB_DB_PASSWORD"; testdb_docker exec -e MYSQL_PWD "${TIDB_CLIENT_ID:-$TESTDB_DB_CONTAINER_ID}" \
      "$client" --protocol=TCP -h127.0.0.1 -u"$TESTDB_DB_USER" -N -e "$1" "$TESTDB_DB_NAME")
  fi
}

# PostgreSQL 导入后执行 postgresql-after-import.sql（TESTDB_PG_AFTER_IMPORT_SQL 可替换路径，供 testdb-selftest.sh 使用）并核对结果：
# 文件缺失、不可读或只有空白，执行失败，输出为空或最后一行不是 last_value|is_called|租户最大编号|角色所属租户最大编号，租户序列的下一次
# 取号（is_called 为 t 时 last_value + 1，否则 last_value）不大于后两列，或访问令牌序列的下一次取号不大于两张令牌表的最大编号时返回 1。
# 成功时 TESTDB_PG_SEQ_STATE 为核对行。
testdb_pg_after_import() {
  local file="${TESTDB_PG_AFTER_IMPORT_SQL:-$TESTDB_SCRIPT_DIR/postgresql-after-import.sql}" sql output state token
  TESTDB_PG_SEQ_STATE=""
  [[ -f "$file" && -r "$file" ]] || { testdb_log "找不到或无法读取 $file"; return 1; }
  sql="$(cat -- "$file")" || { testdb_log "读取 $file 失败"; return 1; }
  # 用 grep 判断有没有非空白字符：macOS 自带 bash 3.2 在 UTF-8 下对 ${sql//[[:space:]]/} 的替换随文件长度超线性变慢（7 KB 约 13 秒）
  grep -q '[^[:space:]]' -- "$file" || { testdb_log "$file 是空文件"; return 1; }
  output="$(testdb_db_query "$sql")" || { testdb_log "执行 $file 失败"; return 1; }
  # psql 先输出 DO 块的命令标签「DO」，最后一行才是核对行
  state="${output##*$'\n'}"
  if [[ ! "$state" =~ ^([0-9]+)\|([tf])\|([0-9]*)\|([0-9]*)$ ]]; then
    testdb_log "执行 $file 后没有得到序列核对行（实得：${state:-空}）"; return 1
  fi
  local next=${BASH_REMATCH[1]} tenant_max=${BASH_REMATCH[3]:-0} role_max=${BASH_REMATCH[4]:-0}
  [[ "${BASH_REMATCH[2]}" == t ]] && next=$((next + 1))
  if (( next <= tenant_max || next <= role_max )); then
    testdb_log "system_tenant_seq 下一次取号 ${next} 不大于已用的租户编号（${state}）"; return 1
  fi
  token="$(testdb_db_query "SELECT (CASE WHEN s.is_called THEN s.last_value + 1 ELSE s.last_value END)
      > GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token), (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token))
    FROM system_oauth2_access_token_seq s")" || { testdb_log "核对 system_oauth2_access_token_seq 失败"; return 1; }
  [[ "$token" == t ]] || { testdb_log "system_oauth2_access_token_seq 下一次取号不大于令牌表已用的编号（实得：${token:-空}）"; return 1; }
  TESTDB_PG_SEQ_STATE="$state"
}

testdb_start() {
  TESTDB_RUN_DIR="$1"
  local prefix="$2"
  local init_sql
  case "$TESTDB_DB_KIND" in
    mysql|mariadb|tidb) init_sql="$TESTDB_REPO_ROOT/sql/mysql/ruoyi-vue-pro.sql" ;;
    postgresql|kingbase|opengauss|highgo|oceanbase) init_sql="$TESTDB_REPO_ROOT/sql/$TESTDB_DB_KIND/ruoyi-vue-pro.sql" ;;
    *) testdb_log "未知数据库 $TESTDB_DB_KIND"; return 1 ;;
  esac
  [[ -f "$init_sql" ]] || { testdb_log "找不到初始化脚本 $init_sql"; return 1; }
  testdb_docker version --format '{{.Server.Version}}' >/dev/null 2>&1 \
    || { testdb_log "Docker context $TESTDB_DOCKER_CONTEXT 不可用"; return 1; }

  local hex
  hex="$(testdb_rand_hex 4)"
  TESTDB_DB_CONTAINER_NAME="yudao-family-${prefix}-${TESTDB_DB_KIND}-$hex"
  TESTDB_REDIS_CONTAINER_NAME="yudao-family-${prefix}-redis-$hex"
  TESTDB_LABEL="yudao-server-family.e2e-run=${prefix}-$(date +%Y%m%d%H%M%S)-$hex"
  TESTDB_DB_NAME="yudao_${prefix//-/_}_$(testdb_rand_hex 4)"
  TESTDB_DB_USER="u_$(testdb_rand_hex 4)"
  TESTDB_DB_PASSWORD="$(testdb_rand_hex 16)"
  TESTDB_REDIS_PASSWORD="$(testdb_rand_hex 16)"

  local env_file="$TESTDB_RUN_DIR/db.env" redis_conf="$TESTDB_RUN_DIR/redis.conf"
  (umask 077; if [[ "$TESTDB_DB_KIND" == postgresql ]]; then {
    echo "POSTGRES_DB=$TESTDB_DB_NAME"
    echo "POSTGRES_USER=$TESTDB_DB_USER"
    echo "POSTGRES_PASSWORD=$TESTDB_DB_PASSWORD"
  } >"$env_file"; elif [[ "$TESTDB_DB_KIND" == mysql || "$TESTDB_DB_KIND" == mariadb ]]; then {
    echo "MYSQL_ROOT_PASSWORD=$(testdb_rand_hex 16)"
    echo "MYSQL_DATABASE=$TESTDB_DB_NAME"
    echo "MYSQL_USER=$TESTDB_DB_USER"
    echo "MYSQL_PASSWORD=$TESTDB_DB_PASSWORD"
  } >"$env_file"; fi)
  # Redis 密码写在只读挂载的配置文件里，不出现在容器命令行
  (umask 022; printf 'requirepass %s\nsave ""\nappendonly no\n' "$TESTDB_REDIS_PASSWORD" >"$redis_conf")

  local db_port=3306
  if [[ "$TESTDB_DB_KIND" =~ ^(kingbase|tidb|oceanbase|highgo|opengauss)$ ]]; then
    local RUN_DIR="$TESTDB_RUN_DIR" RUN_LABEL="$TESTDB_LABEL" DB_TIMEOUT_SECONDS="$TESTDB_DB_TIMEOUT"
    local CONTAINER_NAME="$TESTDB_DB_CONTAINER_NAME" INIT_SQL="$init_sql" CONTAINER_ID DB_PORT DB_IMAGE
    local DB_NAME="$TESTDB_DB_NAME" DB_USER="$TESTDB_DB_USER" DB_PASSWORD="$TESTDB_DB_PASSWORD"
    if [[ "$TESTDB_DB_KIND" =~ ^(highgo|opengauss|oceanbase)$ ]]; then
      local REPO_ROOT="$TESTDB_REPO_ROOT" DB_KIND="$TESTDB_DB_KIND" DB_NETWORK_PORT DB_SCHEME
      configure_compatible_db
      if [[ "$DB_SCHEME" == postgres ]]; then
        DB_PASSWORD="$(pg_test_password)"
        TESTDB_DB_PASSWORD="$DB_PASSWORD"
      fi
      "start_$DB_KIND"
      # OceanBase 初始化后返回含租户的登录名，供命令行和数据源 API 使用。
      TESTDB_DB_USER="$DB_USER"
    elif [[ "$TESTDB_DB_KIND" == kingbase ]]; then
      DB_IMAGE="$(kingbase_image)"
      start_kingbase
    else
      DB_IMAGE="pingcap/tidb:v8.5.8"
      start_tidb
    fi
    TESTDB_DB_CONTAINER_ID="$CONTAINER_ID"
    TESTDB_DB_PORT="$DB_PORT"
  elif [[ "$TESTDB_DB_KIND" == postgresql ]]; then
    db_port=5432
    TESTDB_DB_CONTAINER_ID="$(testdb_docker run -d --name "$TESTDB_DB_CONTAINER_NAME" --label "$TESTDB_LABEL" \
      --env-file "$env_file" -p 127.0.0.1::5432 \
      -v "$init_sql:/docker-entrypoint-initdb.d/ruoyi-vue-pro.sql:ro" \
      "$TESTDB_POSTGRES_IMAGE")" || { rm -f "$env_file"; return 1; }
  else
    TESTDB_DB_CONTAINER_ID="$(testdb_docker run -d --name "$TESTDB_DB_CONTAINER_NAME" --label "$TESTDB_LABEL" \
      --env-file "$env_file" -p 127.0.0.1::3306 \
      -v "$init_sql:/docker-entrypoint-initdb.d/ruoyi-vue-pro.sql:ro" \
      "$TESTDB_MYSQL_IMAGE" --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci)" || { rm -f "$env_file"; return 1; }
  fi
  rm -f "$env_file"
  if [[ "$TESTDB_DB_KIND" =~ ^(mysql|mariadb|postgresql)$ ]]; then
    TESTDB_DB_PORT="$(testdb_docker port "$TESTDB_DB_CONTAINER_ID" "$db_port/tcp" | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  fi
  [[ -n "$TESTDB_DB_PORT" ]] || { testdb_log "取不到数据库映射端口"; return 1; }
  testdb_log "数据库容器 $TESTDB_DB_CONTAINER_NAME 端口 127.0.0.1:${TESTDB_DB_PORT}，等待初始化"

  # 初始化阶段的临时实例不开 TCP；能经 TCP 用本轮账号查到 system_tenant 才算就绪
  local deadline=$((SECONDS + TESTDB_DB_TIMEOUT))
  until testdb_db_query "SELECT COUNT(*) FROM system_tenant" >/dev/null 2>&1; do
    if [[ "$(testdb_docker inspect -f '{{.State.Running}}' "$TESTDB_DB_CONTAINER_ID" 2>/dev/null)" != "true" ]]; then
      testdb_docker logs --tail 30 "$TESTDB_DB_CONTAINER_ID" >&2 || true
      testdb_log "数据库容器已退出"; return 1
    fi
    if (( SECONDS >= deadline )); then
      testdb_docker logs --tail 30 "$TESTDB_DB_CONTAINER_ID" >&2 || true
      testdb_log "数据库在 ${TESTDB_DB_TIMEOUT} 秒内没有就绪"; return 1
    fi
    sleep 1
  done
  if [[ "$TESTDB_DB_KIND" == opengauss ]]; then
    TESTDB_DB_VERSION="$(testdb_db_query 'SELECT version()')"
    opengauss_after_import testdb_db_query
  elif [[ "$TESTDB_DB_KIND" =~ ^(postgresql|kingbase|highgo)$ ]]; then
    TESTDB_DB_VERSION="$(testdb_db_query 'SELECT version()')"
    # 原样 PostgreSQL 脚本的 system_tenant_seq 从 167 开始，而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色，
    # 经接口新建的租户落到这些编号上会报 1_002_002_001。执行部署方同样要执行的 postgresql-after-import.sql：把序列推到
    # system_tenant 与所有带 tenant_id 列的表里已用的最大编号（只前移），根 SQL 不改（与 Go run.sh 相同）。同一脚本的第二段推进
    # OAuth2 访问令牌序列，原样导入时不改动（见 dotnet/AGENTS.md 第 13 节「PostgreSQL 主库的差异」）。
    # 全新导入、尚无业务写入，满足脚本「无并发写入」的前提；正常初始化后再复跑一次，核对行必须不变（只前移、可重复执行）
    testdb_pg_after_import || return 1
    local first="$TESTDB_PG_SEQ_STATE"
    testdb_pg_after_import || return 1
    [[ "$TESTDB_PG_SEQ_STATE" == "$first" ]] \
      || { testdb_log "复跑 postgresql-after-import.sql 后核对行改变（${first} → ${TESTDB_PG_SEQ_STATE}）"; return 1; }
    testdb_log "system_tenant_seq 已推到 ${first%%|*}（${first}），复跑不变"
  else
    TESTDB_DB_VERSION="$TESTDB_DB_KIND $(testdb_db_query 'SELECT VERSION()')"
  fi
  TESTDB_MYSQL_VERSION="$TESTDB_DB_VERSION"
  testdb_log "$TESTDB_DB_VERSION 已就绪"

  TESTDB_REDIS_CONTAINER_ID="$(testdb_docker run -d --name "$TESTDB_REDIS_CONTAINER_NAME" --label "$TESTDB_LABEL" \
    -p 127.0.0.1::6379 -v "$redis_conf:/usr/local/etc/redis/redis.conf:ro" \
    "$TESTDB_REDIS_IMAGE" redis-server /usr/local/etc/redis/redis.conf)" || return 1
  TESTDB_REDIS_PORT="$(testdb_docker port "$TESTDB_REDIS_CONTAINER_ID" 6379/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  [[ -n "$TESTDB_REDIS_PORT" ]] || { testdb_log "取不到 Redis 映射端口"; return 1; }
  deadline=$((SECONDS + 30))
  until [[ "$( (export REDISCLI_AUTH="$TESTDB_REDIS_PASSWORD"; testdb_docker exec -e REDISCLI_AUTH "$TESTDB_REDIS_CONTAINER_ID" redis-cli ping) 2>/dev/null)" == "PONG" ]]; do
    (( SECONDS < deadline )) || { testdb_log "Redis 在 30 秒内没有就绪"; return 1; }
    sleep 0.5
  done
  TESTDB_REDIS_VERSION="$( (export REDISCLI_AUTH="$TESTDB_REDIS_PASSWORD"; testdb_docker exec -e REDISCLI_AUTH "$TESTDB_REDIS_CONTAINER_ID" redis-cli info server) | sed -n 's/^redis_version:\(.*\)\r*$/\1/p' | tr -d '\r')"
  testdb_log "Redis $TESTDB_REDIS_VERSION 已就绪，端口 127.0.0.1:$TESTDB_REDIS_PORT"

  if [[ "$TESTDB_DB_KIND" =~ ^(postgresql|kingbase|highgo|opengauss)$ ]]; then
    TESTDB_DATABASE_URL="postgres://$TESTDB_DB_USER:$TESTDB_DB_PASSWORD@127.0.0.1:$TESTDB_DB_PORT/$TESTDB_DB_NAME"
    if [[ "$TESTDB_DB_KIND" == opengauss ]]; then TESTDB_DATABASE_URL+="?pooling=false"; fi
  else
    local url_user="${TESTDB_DB_USER//@/%40}"
    TESTDB_DATABASE_URL="mysql://$url_user:$TESTDB_DB_PASSWORD@127.0.0.1:$TESTDB_DB_PORT/$TESTDB_DB_NAME"
  fi
  TESTDB_REDIS_URL="redis://:$TESTDB_REDIS_PASSWORD@127.0.0.1:$TESTDB_REDIS_PORT/0"
}

testdb_stop() {
  local name id
  if [[ "$TESTDB_DB_KIND" == tidb && -n "$TESTDB_DB_CONTAINER_NAME" ]]; then
    local RUN_DIR="$TESTDB_RUN_DIR" RUN_LABEL="$TESTDB_LABEL" CONTAINER_NAME="$TESTDB_DB_CONTAINER_NAME"
    cleanup_tidb_client
  fi
  for name in "$TESTDB_DB_CONTAINER_NAME" "$TESTDB_REDIS_CONTAINER_NAME"; do
    [[ -n "$name" && -n "$TESTDB_LABEL" ]] || continue
    # docker run 中途失败时同样按本轮唯一的名称和标签查找，避免误删其它容器
    id="$(testdb_docker ps -aq --filter "name=^/${name}$" --filter "label=$TESTDB_LABEL" 2>/dev/null || true)"
    [[ -n "$id" ]] || continue
    if [[ -n "$TESTDB_RUN_DIR" ]]; then
      testdb_docker logs "$id" >"$TESTDB_RUN_DIR/$name.log" 2>&1 || true
    fi
    if testdb_docker rm -f -v "$id" >/dev/null; then
      testdb_log "已删除容器 $name"
    else
      testdb_log "警告：删除容器 $name 失败，请手动处理"
    fi
  done
  [[ -n "$TESTDB_RUN_DIR" ]] && rm -f "$TESTDB_RUN_DIR/redis.conf" "$TESTDB_RUN_DIR/db.env"
  return 0
}
