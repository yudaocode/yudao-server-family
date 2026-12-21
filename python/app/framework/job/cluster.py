"""集群调度：Redis 原子认领计划，执行锁覆盖处理器调用与重试等待。"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path

from redis.asyncio import Redis

from app.framework.job.handler import JobDefinition

logger = logging.getLogger(__name__)
LEASE_MS = 30_000
LATE_SECONDS = 5


class JobCluster:
    def __init__(
        self,
        redis: Redis,
        current: Callable[[JobDefinition, bool], Awaitable[bool]],
        refresh: Callable[[], Awaitable[None]],
    ) -> None:
        self.redis = redis
        self.current = current
        self.refresh = refresh
        self.wake = asyncio.Event()
        self.claim_script = Path(__file__).with_name("claim.lua").read_text(encoding="utf-8")
        self.owner_script = Path(__file__).with_name("owner.lua").read_text(encoding="utf-8")

    async def poll(self) -> None:
        while True:
            with suppress(TimeoutError):
                await asyncio.wait_for(self.wake.wait(), 1)
            self.wake.clear()
            try:
                async with asyncio.timeout(3):
                    await self.refresh()
            except Exception as error:
                logger.warning("同步集群任务失败", extra={"errorType": type(error).__name__})


class Lease:
    """每次触发使用独立令牌。失锁后只取消处理器或重试等待，保留执行结果写入。"""

    def __init__(self, cluster: JobCluster, definition: JobDefinition) -> None:
        self.cluster = cluster
        prefix = f"job:{{{definition.handler_name}}}:"
        self.last = f"{prefix}{definition.id}:last"
        self.lock = prefix + "lock"
        self.token = secrets.token_hex(16)
        self.lost = False
        self.handler: asyncio.Future[str | None] | None = None
        self.retry_wait: asyncio.Task[bool] | None = None

    async def claim(self, planned: int | None) -> str:
        at = "manual" if planned is None else str(planned // 1000)
        return str(
            await self.cluster.redis.eval(
                self.cluster.claim_script, 2, self.last, self.lock, at, self.token, LEASE_MS, LATE_SECONDS
            )
        )

    async def owner(self, action: str) -> bool:
        try:
            async with asyncio.timeout(5):
                return bool(await self.cluster.redis.eval(self.cluster.owner_script, 1, self.lock, self.token, action))
        except Exception as error:
            logger.warning("集群任务租约操作失败", extra={"errorType": type(error).__name__})
            return False

    async def renew(self) -> bool:
        if not await self.owner(str(LEASE_MS)):
            self.lost = True
            logger.warning("集群任务失去租约", extra={"key": self.lock})
            if self.handler:
                self.handler.cancel()
            if self.retry_wait:
                self.retry_wait.cancel()
        return not self.lost

    async def keep_alive(self) -> None:
        while True:
            await asyncio.sleep(LEASE_MS / 3000)
            if not await self.renew():
                return
