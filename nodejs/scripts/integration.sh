#!/usr/bin/env bash
# Node.js 真库集成测试：新建本轮专用的 MySQL 与 Redis 容器（随机端口、随机库名与凭据），用仓库根
# sql/mysql/ruoyi-vue-pro.sql 初始化（另建一个同一用户可访问的空库 <库名>_peer），运行 test/integration/*.it.ts，结束后删除容器。
# 用法：pnpm test:integration [-- vitest 参数]；环境变量 DOCKER_CONTEXT_NAME（默认 desktop-linux）、
# MYSQL_IMAGE（默认 mysql:8.4）、REDIS_IMAGE（默认 redis:7-alpine）。
set -euo pipefail

NODE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd -- "$NODE_DIR/.." && pwd)"
CONTEXT="${DOCKER_CONTEXT_NAME:-desktop-linux}"
MYSQL_IMAGE="${MYSQL_IMAGE:-mysql:8.4}"
REDIS_IMAGE="${REDIS_IMAGE:-redis:7-alpine}"
INIT_SQL="$REPO_ROOT/sql/mysql/ruoyi-vue-pro.sql"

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

SUCCEEDED=0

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
  printf 'MYSQL_ROOT_PASSWORD=%s\nMYSQL_DATABASE=%s\nMYSQL_USER=%s\nMYSQL_PASSWORD=%s\n' \
    "$(rand_hex 16)" "$DB_NAME" "$DB_USER" "$DB_PASSWORD" >"$RUN_DIR/db.env"
)
(
  umask 022
  printf 'requirepass %s\nsave ""\nappendonly no\n' "$REDIS_PASSWORD" >"$RUN_DIR/redis.conf"
  # 同一服务器上的另一个应用库（空库，同一用户可访问）：核对命名锁按库隔离
  printf 'CREATE DATABASE `%s`;\nGRANT ALL PRIVILEGES ON `%s`.* TO `%s`@`%%`;\n' "$PEER_DB_NAME" "$PEER_DB_NAME" "$DB_USER" >"$RUN_DIR/zz-peer.sql"
)
chmod 755 "$RUN_DIR"

docker_cmd run -d --name "$DB_CONTAINER" --label "$LABEL" --env-file "$RUN_DIR/db.env" -p 127.0.0.1::3306 \
  -v "$INIT_SQL:/docker-entrypoint-initdb.d/ruoyi-vue-pro.sql:ro" -v "$RUN_DIR/zz-peer.sql:/docker-entrypoint-initdb.d/zz-peer.sql:ro" \
  "$MYSQL_IMAGE" --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci >/dev/null
rm -f "$RUN_DIR/db.env"
docker_cmd run -d --name "$REDIS_CONTAINER" --label "$LABEL" -p 127.0.0.1::6379 \
  -v "$RUN_DIR/redis.conf:/usr/local/etc/redis/redis.conf:ro" \
  "$REDIS_IMAGE" redis-server /usr/local/etc/redis/redis.conf >/dev/null
DB_PORT="$(docker_cmd port "$DB_CONTAINER" 3306/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
REDIS_PORT="$(docker_cmd port "$REDIS_CONTAINER" 6379/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
[[ -n "$DB_PORT" && -n "$REDIS_PORT" ]] || fail "取不到映射端口"

deadline=$((SECONDS + 180))
until (export MYSQL_PWD="$DB_PASSWORD"; docker_cmd exec -e MYSQL_PWD "$DB_CONTAINER" \
  mysql --protocol=TCP -h127.0.0.1 -u"$DB_USER" -N -e 'SELECT COUNT(*) FROM system_tenant' "$DB_NAME") >/dev/null 2>&1; do
  [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$DB_CONTAINER" 2>/dev/null)" == "true" ]] || fail "数据库容器已退出"
  (( SECONDS < deadline )) || fail "数据库在 180 秒内没有就绪"
  sleep 1
done
DB_VERSION="$( (export MYSQL_PWD="$DB_PASSWORD"; docker_cmd exec -e MYSQL_PWD "$DB_CONTAINER" \
  mysql --protocol=TCP -h127.0.0.1 -u"$DB_USER" -N -e 'SELECT VERSION()' "$DB_NAME") )"
log "MySQL $DB_VERSION 已就绪（127.0.0.1:${DB_PORT}），Redis 端口 127.0.0.1:$REDIS_PORT"

export YUDAO_TEST_DATABASE_URL="mysql://$DB_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$DB_NAME"
export YUDAO_TEST_PEER_DATABASE_URL="mysql://$DB_USER:$DB_PASSWORD@127.0.0.1:$DB_PORT/$PEER_DB_NAME"
export YUDAO_TEST_REDIS_URL="redis://:$REDIS_PASSWORD@127.0.0.1:$REDIS_PORT/0"
cd -- "$NODE_DIR"
node node_modules/vitest/vitest.mjs run -c vitest.integration.config.ts "$@"
SUCCEEDED=1
