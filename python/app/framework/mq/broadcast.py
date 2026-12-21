"""推送使用的广播传输。所有实例（包括发送方）各消费一次。"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass, field

from redis.asyncio import Redis

type Receive = Callable[[bytes | str, str | bytes | None], Coroutine[object, object, None]]
type Publish = Callable[[bytes, dict[str, str]], Awaitable[None]]
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SenderConfig:
    kind: str
    address: str = field(repr=False)
    topic: str
    group: str
    exchange: str
    queue: str

    @classmethod
    def read(cls, env: Mapping[str, str], domain: str) -> "SenderConfig":
        prefix = f"YUDAO_{domain.upper()}_SENDER_"
        name = "yudao-server-" + domain
        kind = (env.get(prefix + "TYPE") or "local").lower()
        addresses = {
            "local": "",
            "redis": "",
            "rabbitmq": env.get("YUDAO_RABBITMQ_URL") or "amqp://guest:guest@localhost:5672/%2f",
            "kafka": env.get("YUDAO_KAFKA_BOOTSTRAP_SERVERS") or "localhost:9092",
            "rocketmq": env.get("YUDAO_ROCKETMQ_NAME_SERVER") or "127.0.0.1:9876",
        }
        if kind not in addresses:
            raise ValueError(f"{prefix}TYPE 应为 local、redis、rabbitmq、kafka 或 rocketmq")
        return cls(
            kind,
            addresses[kind],
            env.get(prefix + "TOPIC") or name,
            env.get(prefix + "CONSUMER_GROUP") or name + "-consumer",
            env.get(prefix + "EXCHANGE") or name + "-exchange",
            env.get(prefix + "QUEUE") or name + "-queue",
        )


async def stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def subscribe(
    stack: AsyncExitStack, redis: Redis, channel: str, config: SenderConfig, receive: Receive
) -> Publish:
    if config.kind == "redis":
        # 等订阅确认后再允许服务接受请求。PubSub 重连时自动重新订阅。
        pubsub = await stack.enter_async_context(redis.pubsub())
        await pubsub.subscribe(channel)
        async with asyncio.timeout(10):
            await pubsub.get_message(timeout=None)

        async def listen() -> None:
            while True:
                try:
                    async for item in pubsub.listen():
                        if item["type"] == "message":
                            await receive(item["data"], None)
                except Exception as exc:
                    logger.warning("Redis 广播订阅中断，稍后重连：%s", type(exc).__name__)
                    await asyncio.sleep(1)

        stack.push_async_callback(stop, asyncio.create_task(listen()))

        async def publish(body: bytes, headers: dict[str, str]) -> None:
            await redis.publish(channel, body)

        return publish
    if config.kind == "rabbitmq":
        from app.framework.mq.rabbitmq import start as rabbitmq

        return await rabbitmq(stack, config, receive)
    if config.kind == "kafka":
        from app.framework.mq.kafka import start as kafka

        return await kafka(stack, config, receive)
    from app.framework.mq.rocketmq import start as rocketmq

    return await rocketmq(stack, config, receive)
