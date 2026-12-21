"""每个实例声明独立的自动删除队列，连接恢复时由 aio-pika 重新绑定。"""

from contextlib import AsyncExitStack
from uuid import uuid4

import aio_pika

from app.framework.mq.broadcast import Publish, Receive, SenderConfig


async def start(stack: AsyncExitStack, config: SenderConfig, receive: Receive) -> Publish:
    connection = await aio_pika.connect_robust(config.address, reconnect_interval=1, timeout=10)
    stack.push_async_callback(connection.close)
    channel = await connection.channel()
    exchange = await channel.declare_exchange(config.exchange, aio_pika.ExchangeType.TOPIC, durable=True)
    queue = await channel.declare_queue(f"{config.queue}-{uuid4()}", durable=True, auto_delete=True)
    await queue.bind(exchange, routing_key="")

    async def consume(item: aio_pika.abc.AbstractIncomingMessage) -> None:
        async with item.process():
            tenant = item.headers.get("tenant-id")
            await receive(item.body, tenant if isinstance(tenant, bytes) or tenant is None else str(tenant))

    await queue.consume(consume)

    async def publish(body: bytes, headers: dict[str, str]) -> None:
        message = aio_pika.Message(
            body,
            headers=dict(headers),
            content_type="application/json",
            content_encoding="UTF-8",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        )
        await exchange.publish(message, routing_key="", timeout=10)

    return publish
