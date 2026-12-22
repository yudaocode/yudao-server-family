#!/usr/bin/env bash
# 消息队列的发布时限与断线恢复：启动本轮专用的 RabbitMQ、RocketMQ（只绑 127.0.0.1 的随机端口），运行单元测试项目里的
# Yudao.UnitTests.Mq.BrokerRecoveryTests，结束后只删除本轮容器与网络。不需要数据库和 Redis。
# 用法：scripts/mq-test.sh [rabbitmq|rocketmq]（默认两者都跑；RocketMQ 用例空闲等待 150 秒）
# 环境变量：MQ_TEST_RUN_DIR（默认 artifacts/mq/<时间戳>-<随机>）、MQ_TEST_RABBITMQ_IMAGE、MQ_TEST_ROCKETMQ_IMAGE、
#   MQ_TEST_BIN（已构建的 Yudao.UnitTests，可省去重复构建）。
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
kind="${1:-all}"
[[ "$kind" =~ ^(all|rabbitmq|rocketmq)$ ]] || { echo "只能是 rabbitmq 或 rocketmq：$kind" >&2; exit 2; }
context="${TESTDB_DOCKER_CONTEXT:-desktop-linux}"
hex="$(openssl rand -hex 4)"
label="yudao-server-family.mq-run=dotnet-$hex"
rabbit="yudao-family-dotnet-mq-rabbit-$hex"
namesrv="yudao-family-dotnet-mq-namesrv-$hex"
broker="yudao-family-dotnet-mq-broker-$hex"
network="yudao-family-dotnet-mq-$hex"
run_dir="${MQ_TEST_RUN_DIR:-artifacts/mq/$(date +%Y%m%d-%H%M%S)-$hex}"
mkdir -p "$run_dir"
run_dir="$(cd -- "$run_dir" && pwd)"

unset DOCKER_HOST
export DOCKER_CONTEXT="$context"

cleanup() {
  local status=$? name
  trap - EXIT
  for name in "$rabbit" "$broker" "$namesrv"; do
    [[ -n "$(docker ps -aq --filter "name=^/${name}$" --filter "label=$label")" ]] || continue
    docker logs "$name" >"$run_dir/$name.log" 2>&1 || true
    docker rm -f -v "$name" >/dev/null || echo "[mq] 删除容器 $name 失败，请手动处理" >&2
  done
  if [[ -n "$(docker network ls -q --filter "name=^${network}$" --filter "label=$label")" ]]; then
    docker network rm "$network" >/dev/null || true
  fi
  rm -f "$run_dir/rabbit.env"
  echo "[mq] 运行目录 $run_dir"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

wait_until() { # <秒> <说明> <命令...>
  local deadline=$((SECONDS + $1)) what=$2
  shift 2
  until "$@" >/dev/null 2>&1; do
    (( SECONDS < deadline )) || { echo "[mq] 等待${what}超时" >&2; return 1; }
    sleep 1
  done
}

rabbit_started() { docker logs "$rabbit" 2>&1 | grep 'Server startup complete'; }

if [[ "$kind" != rocketmq ]]; then
  password="$(openssl rand -hex 16)"
  (umask 077; printf 'RABBITMQ_DEFAULT_USER=it\nRABBITMQ_DEFAULT_PASS=%s\n' "$password" >"$run_dir/rabbit.env")
  docker run -d --name "$rabbit" --label "$label" --env-file "$run_dir/rabbit.env" -p 127.0.0.1::5672 \
    "${MQ_TEST_RABBITMQ_IMAGE:-rabbitmq:4.2-alpine}" >/dev/null
  # 启动完成前不能 docker exec 任何 rabbitmq 命令：root 会先建出 .erlang.cookie，服务进程读不了而退出
  wait_until 180 " RabbitMQ " rabbit_started
  port="$(docker port "$rabbit" 5672/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  export YUDAO_IT_RABBITMQ_URL="amqp://it:$password@127.0.0.1:$port/%2f" YUDAO_IT_RABBITMQ_CONTAINER="$rabbit"
  echo "[mq] RabbitMQ $(docker exec "$rabbit" rabbitmqctl -q version) 端口 $port"
fi

if [[ "$kind" != rabbitmq ]]; then
  image="${MQ_TEST_ROCKETMQ_IMAGE:-apache/rocketmq:5.5.0}"
  docker network create --label "$label" "$network" >/dev/null
  docker run -d --name "$namesrv" --label "$label" --network "$network" -p 127.0.0.1::9876 \
    -e JAVA_OPT_EXT="-Xms128m -Xmx128m -Xmn64m" "$image" sh mqnamesrv >/dev/null
  # broker 把自己的地址登记给客户端，容器内外必须是同一个端口
  port="$(python3 -I -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
  printf 'brokerClusterName=DefaultCluster\nbrokerName=it\nbrokerId=0\nbrokerIP1=127.0.0.1\nlistenPort=%s\nautoCreateTopicEnable=true\nstorePathRootDir=/store\n' \
    "$port" >"$run_dir/broker.conf"
  # 宿主磁盘使用率超过 broker 的写入水位时会拒绝写入，存储放在 tmpfs
  docker run -d --name "$broker" --label "$label" --network "$network" -p "127.0.0.1:$port:$port" \
    --tmpfs /store:rw,mode=1777,size=1g -e JAVA_OPT_EXT="-Xms512m -Xmx512m -Xmn256m -XX:MaxDirectMemorySize=512m" \
    -v "$run_dir/broker.conf:/tmp/broker.conf:ro" "$image" sh mqbroker -n "$namesrv:9876" -c /tmp/broker.conf >/dev/null
  wait_until 180 " RocketMQ 建主题" docker exec "$broker" sh mqadmin updateTopic -n "$namesrv:9876" -c DefaultCluster \
    -t yudao-server-websocket -r 4 -w 4
  name_port="$(docker port "$namesrv" 9876/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  export YUDAO_IT_ROCKETMQ_NAME_SERVER="127.0.0.1:$name_port"
  echo "[mq] RocketMQ $image 端口 $port"
fi

filter=(-class Yudao.UnitTests.Mq.BrokerRecoveryTests)
if [[ -n "${MQ_TEST_BIN:-}" ]]; then
  DOTNET_ROOT="${DOTNET_ROOT:-$PWD/.dotnet}" "$MQ_TEST_BIN" "${filter[@]}" 2>&1 | tee "$run_dir/test.log"
else
  scripts/dotnet.sh test --project tests/UnitTests --filter-class Yudao.UnitTests.Mq.BrokerRecoveryTests 2>&1 | tee "$run_dir/test.log"
fi
