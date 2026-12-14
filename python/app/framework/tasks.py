"""提交后的副作用（清缓存、写缓存）：不随请求取消，停机时有界地等它们结束。

事件循环只弱引用任务，请求协程被取消后 `asyncio.shield` 里的任务可能被回收，所以这里保留强引用，结束时自动移除。
停机时先等这些任务（有上限），超时的取消掉，再关闭 Redis 与数据库连接，避免在已关闭的连接上执行。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

logger = logging.getLogger(__name__)


class PostCommitTasks:
    def __init__(self) -> None:
        self._pending: set[asyncio.Task[None]] = set()

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    async def run(self, coro: Coroutine[Any, Any, None]) -> None:
        """启动任务并等待它结束；调用方被取消时任务照常执行完，之后的异常由这里取回并记日志。"""
        await self.wait(self.start(coro))

    def start(self, coro: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        """只启动任务（保留强引用，结束时移除），不让出事件循环；之后由调用方 wait 或 detach。用在提交后还要等待别的
        步骤（如释放命名锁）的地方：确认提交后立即 start，后面的等待被取消也不会漏掉这个任务。"""
        task = asyncio.ensure_future(coro)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        return task

    async def wait(self, task: asyncio.Task[None]) -> None:
        """等待 start 启动的任务；调用方被取消时任务照常执行完，之后的异常由这里取回并记日志。"""
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            self.detach(task)
            raise

    @staticmethod
    def detach(task: asyncio.Task[None]) -> None:
        """调用方不再等待 start 启动的任务：任务照常执行完，异常取回后记日志。"""
        task.add_done_callback(_log_unobserved_failure)

    async def drain(self, limit_seconds: float) -> None:
        """等待仍在执行的任务，最多 limit_seconds 秒；到时仍未结束的取消并等其退出（不取消已完成的）。"""
        pending = set(self._pending)
        if not pending:
            return
        _, unfinished = await asyncio.wait(pending, timeout=limit_seconds)
        if not unfinished:
            return
        logger.warning("停机时仍有提交后的任务未完成，已取消", extra={"count": len(unfinished)})
        for task in unfinished:
            task.cancel()
        await asyncio.wait(unfinished)


def _log_unobserved_failure(task: asyncio.Task[None]) -> None:
    """调用方已取消、没人再等的任务：取回异常（避免 asyncio 的 "Task exception was never retrieved"，那条日志会带
    异常原文），按应用日志的安全投影记录。"""
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error("提交后的任务失败", exc_info=error)
