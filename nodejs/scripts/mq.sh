#!/usr/bin/env bash
# 推送总线的故障恢复测试：新建本轮专用的 RabbitMQ 与 Kafka 容器（随机名称与端口），运行 test/mq/*.mq.ts，结束后删除容器。
# 用法：bash scripts/mq.sh [vitest 参数]；环境变量 DOCKER_CONTEXT_NAME（默认 desktop-linux）、RABBITMQ_IMAGE（默认
# rabbitmq:4.2-alpine）、KAFKA_IMAGE（默认 apache/kafka:3.9.1）。
set -euo pipefail

NODE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
CONTEXT="${DOCKER_CONTEXT_NAME:-desktop-linux}"
RABBITMQ_IMAGE="${RABBITMQ_IMAGE:-rabbitmq:4.2-alpine}"
KAFKA_IMAGE="${KAFKA_IMAGE:-apache/kafka:3.9.1}"

log() { printf '[nodejs-mq] %s\n' "$*" >&2; }
fail() { log "失败：$*"; exit 1; }
docker_cmd() {
  env -u DOCKER_HOST -u DOCKER_CONTEXT -u DOCKER_TLS_VERIFY -u DOCKER_CERT_PATH docker --context "$CONTEXT" "$@"
}
rand_hex() { node -e 'process.stdout.write(require("node:crypto").randomBytes(Number(process.argv[1])).toString("hex"))' "$1"; }
free_port() { node -e 'const s=require("node:net").createServer().listen(0,"127.0.0.1",()=>{console.log(s.address().port);s.close()})'; }

RUN_HEX="$(rand_hex 4)"
LABEL="yudao-server-family.it-run=nodejs-mq-$RUN_HEX"
RABBITMQ_CONTAINER="yudao-family-it-nodejs-rabbitmq-$RUN_HEX"
KAFKA_CONTAINER="yudao-family-it-nodejs-kafka-$RUN_HEX"
RABBITMQ_USER="it_$(rand_hex 4)"
RABBITMQ_PASSWORD="$(rand_hex 16)"

cleanup() {
  local status=$? name id
  trap - EXIT INT TERM
  for name in "$RABBITMQ_CONTAINER" "$KAFKA_CONTAINER"; do
    id="$(docker_cmd ps -aq --filter "name=^/${name}$" --filter "label=$LABEL" 2>/dev/null || true)"
    if [[ -n "$id" ]]; then
      docker_cmd rm -f -v "$id" >/dev/null && log "已删除容器 $name" || log "警告：删除容器 $name 失败，请手动处理"
    fi
  done
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

export RABBITMQ_DEFAULT_USER="$RABBITMQ_USER" RABBITMQ_DEFAULT_PASS="$RABBITMQ_PASSWORD"
docker_cmd run -d --name "$RABBITMQ_CONTAINER" --label "$LABEL" -e RABBITMQ_DEFAULT_USER -e RABBITMQ_DEFAULT_PASS \
  -p 127.0.0.1::5672 "$RABBITMQ_IMAGE" >/dev/null
RABBITMQ_PORT="$(docker_cmd port "$RABBITMQ_CONTAINER" 5672/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
[[ -n "$RABBITMQ_PORT" ]] || fail "取不到 RabbitMQ 映射端口"

# 对外地址写在监听配置里，容器内外用同一个端口
KAFKA_PORT="$(free_port)"
docker_cmd run -d --name "$KAFKA_CONTAINER" --label "$LABEL" -p "127.0.0.1:$KAFKA_PORT:$KAFKA_PORT" \
  -e KAFKA_NODE_ID=1 -e KAFKA_PROCESS_ROLES=broker,controller \
  -e "KAFKA_LISTENERS=PLAINTEXT://:$KAFKA_PORT,CONTROLLER://:19093" \
  -e "KAFKA_ADVERTISED_LISTENERS=PLAINTEXT://127.0.0.1:$KAFKA_PORT" \
  -e KAFKA_CONTROLLER_LISTENER_NAMES=CONTROLLER \
  -e KAFKA_LISTENER_SECURITY_PROTOCOL_MAP=CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT \
  -e KAFKA_CONTROLLER_QUORUM_VOTERS=1@localhost:19093 \
  -e KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR=1 -e KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS=0 \
  -e KAFKA_AUTHORIZER_CLASS_NAME=org.apache.kafka.metadata.authorizer.StandardAuthorizer \
  -e KAFKA_ALLOW_EVERYONE_IF_NO_ACL_FOUND=true -e KAFKA_HEAP_OPTS=-Xmx512m \
  "$KAFKA_IMAGE" >/dev/null

log "等待 RabbitMQ、Kafka 就绪"
ready=0
for _ in $(seq 1 90); do
  # 先看启动日志：服务端创建 .erlang.cookie 之前以 root 执行诊断命令，会抢先建出服务端读不了的 cookie
  if docker_cmd logs "$RABBITMQ_CONTAINER" 2>&1 | grep -c 'Server startup complete' >/dev/null &&
    docker_cmd exec -u rabbitmq "$RABBITMQ_CONTAINER" rabbitmq-diagnostics -q check_port_connectivity >/dev/null 2>&1 &&
    docker_cmd exec "$KAFKA_CONTAINER" /opt/kafka/bin/kafka-topics.sh --bootstrap-server "127.0.0.1:$KAFKA_PORT" --list >/dev/null 2>&1; then
    ready=1
    break
  fi
  # 容器已退出时不再等
  [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$RABBITMQ_CONTAINER" "$KAFKA_CONTAINER" 2>/dev/null)" == $'true\ntrue' ]] || break
  sleep 2
done
if [[ $ready -ne 1 ]]; then
  for name in "$RABBITMQ_CONTAINER" "$KAFKA_CONTAINER"; do
    log "$name 的日志末尾："
    docker_cmd logs --tail 30 "$name" >&2 || true
  done
  fail "RabbitMQ 或 Kafka 未就绪"
fi

export YUDAO_TEST_DOCKER_CONTEXT="$CONTEXT"
export YUDAO_TEST_RABBITMQ_CONTAINER="$RABBITMQ_CONTAINER" YUDAO_TEST_KAFKA_CONTAINER="$KAFKA_CONTAINER"
export YUDAO_TEST_RABBITMQ_URL="amqp://$RABBITMQ_USER:$RABBITMQ_PASSWORD@127.0.0.1:$RABBITMQ_PORT"
export YUDAO_TEST_KAFKA_ADDRESS="127.0.0.1:$KAFKA_PORT"
cd -- "$NODE_DIR"
pnpm exec vitest run --config vitest.mq.config.ts "$@"
