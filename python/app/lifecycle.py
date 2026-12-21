"""资源与生命周期：打开数据库与 Redis 并只读检查表结构，停机时按顺序结束长连接、排空后台任务、关闭资源。

停机顺序：定时任务调度器 standby、关闭 SSE 与 WebSocket 长连接 → 有界地等提交后副作用、后台邮件与短信发送、执行中的
定时任务处理器、API 日志写入结束 → 关闭 Redis 与数据库。uvicorn 的 `Server` 在停止接收之前先结束长连接。启动时数据库与
Redis 就绪后 `start_services` 加载定时任务。
"""

from __future__ import annotations

import logging
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import uvicorn
from redis.asyncio import Redis

from app.config import Config
from app.framework import redis as redis_support
from app.framework.db import Database, check_columns
from app.infra.models.tables import required_columns as infra_required_columns
from app.system.models.tables import required_columns

if TYPE_CHECKING:
    from app.assembly import Services

logger = logging.getLogger(__name__)

# 停机时等待提交后副作用（Redis 缓存写入、删除，操作日志写入）的上限，超时的任务取消
POST_COMMIT_DRAIN_SECONDS = 10.0
# 停机时等执行中的定时任务处理器的上限，到期取消处理器，再宽限 `framework.job.scheduler.STOP_GRACE` 秒写完执行日志
JOB_STOP_WAIT_SECONDS = 10.0


@dataclass
class Resources:
    database: Database
    redis: Redis

    async def close(self) -> None:
        await self.redis.aclose()
        await self.database.dispose()


async def open_resources(config: Config) -> Resources:
    database = Database.connect(config.database_url, config.time_zone, config.max_open_conns)
    redis = redis_support.connect(config.redis_url)
    try:
        async with database.session() as session:
            await check_columns(session, {**required_columns(), **infra_required_columns()})
        await redis.ping()
    except BaseException:
        await redis.aclose()
        await database.dispose()
        raise
    return Resources(database, redis)


async def start_services(services: Services) -> None:
    """启动：数据库与 Redis 就绪后加载开启的定时任务并开始调度（Java 启动时 Quartz 恢复存储里的任务）。"""
    await services.jobs.start()


async def close_long_connections(services: Services) -> None:
    """停机的第一步（先于 HTTP 服务等待在途请求）：定时任务调度器停止接受触发（standby，不等待：此后不再触发、不再开始
    新的尝试，执行中的处理器继续），向 SSE 长连接发 close SHUTDOWN 并结束响应，WebSocket 会话以 1001 关闭。对应 Spring
    先停 SchedulerFactoryBean（SmartLifecycle，Quartz standby）、再优雅关闭 Web 服务器的顺序。可重复调用。"""
    services.scheduler.standby()
    try:
        if services.sse_handler is not None:
            await services.sse_handler.shutdown()
    finally:
        await services.ws_handler.shutdown()


async def shutdown(services: Services, resources: Resources) -> None:
    """先有界地等提交后的缓存写入、删除、操作日志、后台邮件与短信发送、API 日志写入结束，再关闭 Redis 和数据库。"""
    try:
        await close_long_connections(services)
        await services.post_commit.drain(POST_COMMIT_DRAIN_SECONDS)
        if not await services.mails.drain(POST_COMMIT_DRAIN_SECONDS):
            logger.warning("停机时仍有邮件在发送，已取消，日志保持 INIT")
        if not await services.sms.drain(POST_COMMIT_DRAIN_SECONDS):
            logger.warning("停机时仍有短信在发送，已取消")
        # 等执行中的处理器结束并写完执行日志（到期后取消处理器，再宽限几秒），之后不再写库
        if not await services.scheduler.stop(JOB_STOP_WAIT_SECONDS):
            logger.warning("停机时仍有定时任务在执行，已取消")
        await services.api_log_dispatcher.close(POST_COMMIT_DRAIN_SECONDS)
    finally:
        await resources.close()


class Server(uvicorn.Server):
    """停机时先结束长连接，再按 uvicorn 的顺序停止接收、等待在途请求（timeout_graceful_shutdown）与应用关闭；
    否则 SSE 长连接会一直占住优雅停机的等待（Java 的 SseHeartbeatScheduler 是 SmartLifecycle，先于 Web 服务停止）。"""

    def __init__(self, config: uvicorn.Config, before_shutdown: Callable[[], Awaitable[None]]) -> None:
        super().__init__(config)
        self._before_shutdown = before_shutdown

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        try:
            await self._before_shutdown()
        except Exception:
            logger.exception("停机时关闭长连接失败")
        await super().shutdown(sockets)
