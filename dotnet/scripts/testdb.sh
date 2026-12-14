#!/usr/bin/env bash
# 本轮专用的数据库（MySQL 或 PostgreSQL）与 Redis 容器（供 integration-test.sh 与 e2e/dotnet/run.sh 引用，不单独执行）。
#
# testdb_start <运行目录> <标签前缀>：在 Docker context（默认 desktop-linux，忽略 DOCKER_HOST 等变量）新建数据库
#   （TESTDB_DB_KIND=mysql 时 mysql:8.4，postgresql 时 postgres:17-alpine）与 redis:7-alpine，库名、账号、密码随机生成，
#   只绑定 127.0.0.1 的随机端口，用仓库根 sql/mysql/ruoyi-vue-pro.sql 或 sql/postgresql/ruoyi-vue-pro.sql 只读挂载初始化；
#   PostgreSQL 导入后把 system_tenant_seq 推过已用的最大租户编号（见 dotnet/AGENTS.md 第 13 节）。就绪后设置
#   TESTDB_DATABASE_URL、TESTDB_REDIS_URL、TESTDB_DB_*、TESTDB_REDIS_* 与 TESTDB_DB_VERSION（同时写 TESTDB_MYSQL_VERSION，
#   兼容旧引用）、TESTDB_REDIS_VERSION。
# testdb_stop：按本轮唯一的名称与标签删除这两个容器及匿名卷，不碰其它容器。
# 环境变量：TESTDB_DB_KIND（mysql 默认、postgresql）、TESTDB_DOCKER_CONTEXT、TESTDB_MYSQL_IMAGE、TESTDB_POSTGRES_IMAGE、
#   TESTDB_REDIS_IMAGE、TESTDB_DB_TIMEOUT（秒，默认 240）。

TESTDB_SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TESTDB_REPO_ROOT="$(cd -- "$TESTDB_SCRIPT_DIR/../.." && pwd)"
TESTDB_DOCKER_CONTEXT="${TESTDB_DOCKER_CONTEXT:-desktop-linux}"
TESTDB_DB_KIND="${TESTDB_DB_KIND:-mysql}"
TESTDB_MYSQL_IMAGE="${TESTDB_MYSQL_IMAGE:-mysql:8.4}"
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

testdb_db_query() {
  if [[ "$TESTDB_DB_KIND" == postgresql ]]; then
    (export PGPASSWORD="$TESTDB_DB_PASSWORD"; testdb_docker exec -e PGPASSWORD "$TESTDB_DB_CONTAINER_ID" \
      psql -X -h 127.0.0.1 -U "$TESTDB_DB_USER" -d "$TESTDB_DB_NAME" -At -v ON_ERROR_STOP=1 -c "$1")
  else
    (export MYSQL_PWD="$TESTDB_DB_PASSWORD"; testdb_docker exec -e MYSQL_PWD "$TESTDB_DB_CONTAINER_ID" \
      mysql --protocol=TCP -h127.0.0.1 -u"$TESTDB_DB_USER" -N -e "$1" "$TESTDB_DB_NAME")
  fi
}

testdb_start() {
  TESTDB_RUN_DIR="$1"
  local prefix="$2"
  [[ "$TESTDB_DB_KIND" == mysql || "$TESTDB_DB_KIND" == postgresql ]] \
    || { testdb_log "TESTDB_DB_KIND 只能是 mysql 或 postgresql"; return 1; }
  local init_sql="$TESTDB_REPO_ROOT/sql/$TESTDB_DB_KIND/ruoyi-vue-pro.sql"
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
  } >"$env_file"; else {
    echo "MYSQL_ROOT_PASSWORD=$(testdb_rand_hex 16)"
    echo "MYSQL_DATABASE=$TESTDB_DB_NAME"
    echo "MYSQL_USER=$TESTDB_DB_USER"
    echo "MYSQL_PASSWORD=$TESTDB_DB_PASSWORD"
  } >"$env_file"; fi)
  # Redis 密码写在只读挂载的配置文件里，不出现在容器命令行
  (umask 022; printf 'requirepass %s\nsave ""\nappendonly no\n' "$TESTDB_REDIS_PASSWORD" >"$redis_conf")

  local db_port=3306
  if [[ "$TESTDB_DB_KIND" == postgresql ]]; then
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
  TESTDB_DB_PORT="$(testdb_docker port "$TESTDB_DB_CONTAINER_ID" "$db_port/tcp" | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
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
  if [[ "$TESTDB_DB_KIND" == postgresql ]]; then
    TESTDB_DB_VERSION="PostgreSQL $(testdb_db_query 'SHOW server_version')"
    # 原样 PostgreSQL 脚本的 system_tenant_seq 从 167 开始，而种子 system_role 已有 tenant_id 为 167～172 的「租户管理员」角色，
    # 经接口新建的租户落到这些编号上会报 1_002_002_001。把序列推到 system_tenant 与所有带 tenant_id 列的表里已用的最大编号
    # （只前移），根 SQL 不改（与 Go run.sh 相同）。
    testdb_db_query "DO \$\$ DECLARE t text; m bigint; used bigint; BEGIN
      SELECT COALESCE(MAX(id), 0) INTO used FROM system_tenant;
      FOR t IN SELECT DISTINCT CAST(table_name AS text) FROM information_schema.columns
               WHERE table_schema = current_schema() AND column_name = 'tenant_id' LOOP
        EXECUTE format('SELECT COALESCE(MAX(tenant_id), 0) FROM %I', t) INTO m;
        used := GREATEST(used, m);
      END LOOP;
      IF (SELECT last_value FROM system_tenant_seq) <= used THEN
        PERFORM setval('system_tenant_seq', used);
      END IF;
    END \$\$;" >/dev/null || { testdb_log "推进 system_tenant_seq 失败"; return 1; }
    testdb_log "system_tenant_seq 已推到 $(testdb_db_query 'SELECT last_value FROM system_tenant_seq')"
  else
    TESTDB_DB_VERSION="MySQL $(testdb_db_query 'SELECT VERSION()')"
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

  if [[ "$TESTDB_DB_KIND" == postgresql ]]; then
    TESTDB_DATABASE_URL="postgres://$TESTDB_DB_USER:$TESTDB_DB_PASSWORD@127.0.0.1:$TESTDB_DB_PORT/$TESTDB_DB_NAME"
  else
    TESTDB_DATABASE_URL="mysql://$TESTDB_DB_USER:$TESTDB_DB_PASSWORD@127.0.0.1:$TESTDB_DB_PORT/$TESTDB_DB_NAME"
  fi
  TESTDB_REDIS_URL="redis://:$TESTDB_REDIS_PASSWORD@127.0.0.1:$TESTDB_REDIS_PORT/0"
}

testdb_stop() {
  local name id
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
