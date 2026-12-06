#!/usr/bin/env bash
# 本轮专用的 MySQL 与 Redis 容器（供 integration-test.sh 与 e2e/dotnet/run.sh 引用，不单独执行）。
#
# testdb_start <运行目录> <标签前缀>：在 Docker context（默认 desktop-linux，忽略 DOCKER_HOST 等变量）新建 mysql:8.4 与
#   redis:7-alpine，库名、账号、密码随机生成，只绑定 127.0.0.1 的随机端口，用仓库根 sql/mysql/ruoyi-vue-pro.sql
#   只读挂载初始化。就绪后设置 TESTDB_DATABASE_URL、TESTDB_REDIS_URL、TESTDB_DB_*、TESTDB_REDIS_* 与 TESTDB_MYSQL_VERSION、
#   TESTDB_REDIS_VERSION。
# testdb_stop：按本轮唯一的名称与标签删除这两个容器及匿名卷，不碰其它容器。
# 环境变量：TESTDB_DOCKER_CONTEXT、TESTDB_MYSQL_IMAGE、TESTDB_REDIS_IMAGE、TESTDB_DB_TIMEOUT（秒，默认 240）。

TESTDB_SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TESTDB_REPO_ROOT="$(cd -- "$TESTDB_SCRIPT_DIR/../.." && pwd)"
TESTDB_DOCKER_CONTEXT="${TESTDB_DOCKER_CONTEXT:-desktop-linux}"
TESTDB_MYSQL_IMAGE="${TESTDB_MYSQL_IMAGE:-mysql:8.4}"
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
  (export MYSQL_PWD="$TESTDB_DB_PASSWORD"; testdb_docker exec -e MYSQL_PWD "$TESTDB_DB_CONTAINER_ID" \
    mysql --protocol=TCP -h127.0.0.1 -u"$TESTDB_DB_USER" -N -e "$1" "$TESTDB_DB_NAME")
}

testdb_start() {
  TESTDB_RUN_DIR="$1"
  local prefix="$2"
  local init_sql="$TESTDB_REPO_ROOT/sql/mysql/ruoyi-vue-pro.sql"
  [[ -f "$init_sql" ]] || { testdb_log "找不到初始化脚本 $init_sql"; return 1; }
  testdb_docker version --format '{{.Server.Version}}' >/dev/null 2>&1 \
    || { testdb_log "Docker context $TESTDB_DOCKER_CONTEXT 不可用"; return 1; }

  local hex
  hex="$(testdb_rand_hex 4)"
  TESTDB_DB_CONTAINER_NAME="yudao-family-${prefix}-mysql-$hex"
  TESTDB_REDIS_CONTAINER_NAME="yudao-family-${prefix}-redis-$hex"
  TESTDB_LABEL="yudao-server-family.e2e-run=${prefix}-$(date +%Y%m%d%H%M%S)-$hex"
  TESTDB_DB_NAME="yudao_${prefix//-/_}_$(testdb_rand_hex 4)"
  TESTDB_DB_USER="u_$(testdb_rand_hex 4)"
  TESTDB_DB_PASSWORD="$(testdb_rand_hex 16)"
  TESTDB_REDIS_PASSWORD="$(testdb_rand_hex 16)"

  local env_file="$TESTDB_RUN_DIR/db.env" redis_conf="$TESTDB_RUN_DIR/redis.conf"
  (umask 077; {
    echo "MYSQL_ROOT_PASSWORD=$(testdb_rand_hex 16)"
    echo "MYSQL_DATABASE=$TESTDB_DB_NAME"
    echo "MYSQL_USER=$TESTDB_DB_USER"
    echo "MYSQL_PASSWORD=$TESTDB_DB_PASSWORD"
  } >"$env_file")
  # Redis 密码写在只读挂载的配置文件里，不出现在容器命令行
  (umask 022; printf 'requirepass %s\nsave ""\nappendonly no\n' "$TESTDB_REDIS_PASSWORD" >"$redis_conf")

  TESTDB_DB_CONTAINER_ID="$(testdb_docker run -d --name "$TESTDB_DB_CONTAINER_NAME" --label "$TESTDB_LABEL" \
    --env-file "$env_file" -p 127.0.0.1::3306 \
    -v "$init_sql:/docker-entrypoint-initdb.d/ruoyi-vue-pro.sql:ro" \
    "$TESTDB_MYSQL_IMAGE" --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci)" || return 1
  rm -f "$env_file"
  TESTDB_DB_PORT="$(testdb_docker port "$TESTDB_DB_CONTAINER_ID" 3306/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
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
  TESTDB_MYSQL_VERSION="MySQL $(testdb_db_query 'SELECT VERSION()')"
  testdb_log "$TESTDB_MYSQL_VERSION 已就绪"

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

  TESTDB_DATABASE_URL="mysql://$TESTDB_DB_USER:$TESTDB_DB_PASSWORD@127.0.0.1:$TESTDB_DB_PORT/$TESTDB_DB_NAME"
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
