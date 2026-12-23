"""RocketMQ 经典协议，SDK 的消费线程把消息交给 ASGI 事件循环。"""

import asyncio
import logging
from contextlib import AsyncExitStack
from typing import Any
from uuid import uuid4

from client.consumer import DefaultMQPushConsumer
from client.consumer_result import ConsumeConcurrentlyStatus
from client.producer import DefaultMQProducer, SendStatus
from common.message import Message
from remoting.protocol.heartbeat import MessageModel

from app.framework.mq.broadcast import Publish, Receive, SenderConfig

logger = logging.getLogger(__name__)


async def start(stack: AsyncExitStack, config: SenderConfig, receive: Receive) -> Publish:
    loop = asyncio.get_running_loop()

    class Listener:
        def consume_message(self, messages: list[Any], context: Any) -> Any:
            for item in messages:
                delivery = receive(bytes(item.body), item.get_property("tenant-id"))
                asyncio.run_coroutine_threadsafe(delivery, loop).result()
            return ConsumeConcurrentlyStatus.CONSUME_SUCCESS

    producer = DefaultMQProducer(config.group + "-producer")
    producer.set_namesrv_addr(config.address)
    producer.set_instance_name(uuid4().hex)
    stack.push_async_callback(asyncio.to_thread, producer.shutdown)
    await asyncio.to_thread(producer.start)
    consumer = DefaultMQPushConsumer(config.group)
    consumer.set_instance_name(uuid4().hex)
    consumer.set_namesrv_addr(config.address)
    consumer.set_message_model(MessageModel.BROADCASTING)
    consumer.subscribe(config.topic, "*")
    consumer.set_message_listener(Listener())
    stack.push_async_callback(asyncio.to_thread, consumer.shutdown)
    await asyncio.to_thread(consumer.start)
    # 主题还没建时同 Java 照常启动，SDK 定时重新分配队列；NameServer 连不上时上一行抛错，启动失败，也同 Java
    if not consumer.assigned_queue_count():
        logger.warning("RocketMQ 主题 %s 还没有分配到消费队列，等待重新分配", config.topic)

    async def publish(body: bytes, headers: dict[str, str]) -> None:
        message = Message(config.topic, body)
        for key, value in headers.items():
            message.set_user_property(key, value)
        result = await asyncio.to_thread(producer.send, message, 3000)
        if result.send_status != SendStatus.SEND_OK:
            raise RuntimeError("RocketMQ 发送失败")

    return publish
