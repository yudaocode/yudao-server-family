"""直接分配全部分区，从启动时的末尾读取，实例间不分摊消息。"""

import asyncio
import logging
from contextlib import AsyncExitStack

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError

from app.framework.mq.broadcast import Publish, Receive, SenderConfig, stop

logger = logging.getLogger(__name__)


async def start(stack: AsyncExitStack, config: SenderConfig, receive: Receive) -> Publish:
    admin = AIOKafkaAdminClient(bootstrap_servers=config.address, request_timeout_ms=10000)
    try:
        await admin.start()
        if config.topic not in await admin.list_topics():
            try:
                await admin.create_topics([NewTopic(config.topic, 1, 1)])
            except TopicAlreadyExistsError:
                pass  # 并发启动的另一实例已创建
    finally:
        await admin.close()
    producer = AIOKafkaProducer(bootstrap_servers=config.address, request_timeout_ms=10000)
    stack.push_async_callback(producer.stop)
    await producer.start()
    consumer = AIOKafkaConsumer(bootstrap_servers=config.address, enable_auto_commit=False, group_id=None)
    stack.push_async_callback(consumer.stop)
    await consumer.start()
    async with asyncio.timeout(15):
        ids = await producer.partitions_for(config.topic)
        partitions = [TopicPartition(config.topic, i) for i in ids]
        consumer.assign(partitions)
        for partition, offset in (await consumer.end_offsets(partitions)).items():
            consumer.seek(partition, offset)

    async def listen() -> None:
        while True:
            try:
                record = await consumer.getone()
                await receive(record.value, dict(record.headers).get("tenant-id"))
            except Exception as exc:
                logger.warning("Kafka 广播消费失败：%s", type(exc).__name__)
                await asyncio.sleep(1)

    stack.push_async_callback(stop, asyncio.create_task(listen()))

    async def publish(body: bytes, headers: dict[str, str]) -> None:
        try:
            await producer.send_and_wait(config.topic, body, headers=[(k, v.encode()) for k, v in headers.items()])
        except Exception as exc:
            # Java Kafka 发送器只记录异步发送失败。
            logger.warning("Kafka 广播发送失败：%s", type(exc).__name__)

    return publish
