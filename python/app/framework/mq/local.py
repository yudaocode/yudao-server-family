"""进程内消息总线，等价于 Java 的 Spring Event（ApplicationContext#publishEvent）加 @EventListener @Async 的消费者。"""

from __future__ import annotations

import asyncio
import logging
import traceback
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

type Handler[T] = Callable[[T], Awaitable[None]]


class LocalBus:
    """按消息的 Python 类型（精确类型，不含子类）路由，同一类型可有多个消费者，按订阅顺序各建一个后台任务执行
    （Java @Async，Spring 的多个监听器）。

    后台任务复制发送方的 contextvars（租户、登录用户等，对应 Java TTL 透传），但不随发送方的请求取消。
    消费者的异常只记消息类型与异常类型、栈，不记消息体（可能含手机号、验证码），不影响发送方与其它消费者。
    """

    def __init__(self) -> None:
        self._consumers: dict[type[Any], list[Callable[[Any], Awaitable[None]]]] = {}
        self._running: set[asyncio.Task[None]] = set()
        self._idle = asyncio.Event()
        self._idle.set()

    def subscribe[T](self, message_type: type[T], handler: Handler[T]) -> None:
        """订阅类型为 message_type 的消息（Java @EventListener 方法参数的类型）。"""
        self._consumers.setdefault(message_type, []).append(handler)

    def publish(self, message: object) -> int:
        """发送一条消息，立即返回（Java publishEvent + @Async）；返回投递到的消费者数，没有消费者时为 0。

        必须在事件循环里调用。
        """
        message_type = type(message)
        consumers = list(self._consumers.get(message_type, ()))
        for consume in consumers:
            task = asyncio.create_task(self._consume(message_type, consume, message))
            self._running.add(task)
            self._idle.clear()
            task.add_done_callback(self._finished)
        return len(consumers)

    async def wait(self, limit_seconds: float | None = None) -> bool:
        """等待在途的消费结束（停止服务时用）；到时仍有在途消费时返回 False。可重复调用，之后照常可以发送。"""
        if not self._running:
            return True
        try:
            async with asyncio.timeout(limit_seconds):
                await self._idle.wait()
        except TimeoutError:
            return not self._running
        return True

    async def drain(self, limit_seconds: float, grace_seconds: float) -> bool:
        """停止接收请求后等待消费结束，超时取消在途任务并留出收尾时间。"""
        if await self.wait(limit_seconds):
            return True
        for task in self._running:
            task.cancel()
        await self.wait(grace_seconds)
        return False

    @staticmethod
    async def _consume(message_type: type[Any], consume: Callable[[Any], Awaitable[None]], message: object) -> None:
        try:
            await consume(message)
        except Exception as error:
            # 只记类型与栈，不记异常文本与消息体
            logger.error(
                "[mq][消费消息异常] message=%s error=%s\n%s",
                message_type.__qualname__,
                type(error).__name__,
                "".join(traceback.format_tb(error.__traceback__)),
            )

    def _finished(self, task: asyncio.Task[None]) -> None:
        self._running.discard(task)
        if not self._running:
            self._idle.set()
