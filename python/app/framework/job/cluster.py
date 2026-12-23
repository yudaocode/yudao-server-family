"""集群调度：Redis 原子认领计划，执行锁覆盖处理器调用与重试等待。"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path

from redis.asyncio import Redis

from app.framework.job.handler import JobDefinition

logger = logging.getLogger(__name__)
LEASE_MS = 30_000
# 本机时钟比 Redis 快时，最多等多久到计划时刻（秒）
EARLY_SECONDS = 5
# 落后计划时刻超过多久只补一次（Java application.yaml 的 org.quartz.jobStore.misfireThreshold）
MISFIRE_SECONDS = 60
# 单次租约命令的时限（秒）
COMMAND_TIMEOUT = 5.0


class JobCluster:
    def __init__(
        self,
        redis: Redis,
        current: Callable[[JobDefinition, int | None], Awaitable[JobDefinition | None]],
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
        self._deadline = 0.0
        self.handler: asyncio.Future[str | None] | None = None
        self.retry_wait: asyncio.Task[bool] | None = None

    async def claim(self, planned: int | None) -> tuple[str, int]:
        """认领一次触发，返回状态与毫秒数（含义见 claim.lua）。"""
        at = "manual" if planned is None else str(planned // 1000)
        began = time.monotonic()
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT):
                status, wait = await self.cluster.redis.eval(
                    self.cluster.claim_script, 2, self.last, self.lock, at, self.token, LEASE_MS, MISFIRE_SECONDS
                )
        except Exception:
            # 可能已经取得锁、只是应答丢失：尽力释放，否则同一处理器在一个租期内都不能执行
            with suppress(Exception):
                await self.owner("release")
            raise
        self._confirm(began)
        return str(status), int(wait)

    async def owner(self, action: str, limit: float = COMMAND_TIMEOUT) -> bool:
        """续租或释放，返回锁是否仍属于本令牌。Redis 出错时抛出，由调用方决定，不当作失锁。"""
        async with asyncio.timeout(limit):
            return bool(await self.cluster.redis.eval(self.cluster.owner_script, 1, self.lock, self.token, action))

    async def renew(self) -> bool:
        """续租。令牌已不在时立即失锁。Redis 出错时只在上次确认的租期内重试，留出六分之一租期取消处理器。"""
        while not self.lost:
            began = time.monotonic()
            try:
                if await self.owner(str(LEASE_MS), min(COMMAND_TIMEOUT, max(1.0, self._deadline - began))):
                    self._confirm(began)
                    break
            except Exception as error:
                logger.warning("集群任务续租出错", extra={"key": self.lock, "errorType": type(error).__name__})
                retry = LEASE_MS / 30_000
                if time.monotonic() + retry < self._deadline:
                    await asyncio.sleep(retry)
                    continue
            self._lose()
        return not self.lost

    async def release(self) -> None:
        try:
            if not await self.owner("release"):
                logger.warning("集群任务释放时租约已不属于本次执行", extra={"key": self.lock})
        except Exception as error:
            logger.warning("集群任务释放租约失败", extra={"key": self.lock, "errorType": type(error).__name__})

    def _confirm(self, began: float) -> None:
        # 从发出命令前起算，不晚于 Redis 上的到期时刻
        self._deadline = began + LEASE_MS / 1000 * 5 / 6

    def _lose(self) -> None:
        self.lost = True
        logger.warning("集群任务失去租约", extra={"key": self.lock})
        if self.handler:
            self.handler.cancel()
        if self.retry_wait:
            self.retry_wait.cancel()

    async def keep_alive(self) -> None:
        while True:
            await asyncio.sleep(LEASE_MS / 3000)
            if not await self.renew():
                return
