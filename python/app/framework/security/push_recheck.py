"""推送连接的凭据复核（与 Java 的差异，家族做法，同 PHP 网关与 .NET `PushCredentialRecheckService`）。

Java 的 WebSocket 只在握手时认证，SSE 只在心跳时按建连时令牌的过期时间关闭；登出、令牌被删除后连接仍保持。这里每隔复核
间隔用建连时的令牌重新校验（`SecurityBackend.check_access_token`，访问令牌查不到时按刷新令牌），令牌失效时 WebSocket 以
4401 `TOKEN_INVALID` 关闭、SSE 发 close TOKEN_INVALID 后结束；复核时数据库或 Redis 故障只记警告、保留连接。两种连接各自
按间隔计时（上一轮结束后再计时），一轮内逐个复核；SSE 关闭时只复核 WebSocket。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.framework.common.exception import ServiceException
from app.framework.security.backend import SecurityBackend
from app.framework.sse.close_reason import REASON_TOKEN_INVALID
from app.framework.sse.manager import Manager as SseManager
from app.framework.websocket.session import SessionManager

logger = logging.getLogger(__name__)

# 令牌失效时 WebSocket 的关闭码与原因
CLOSE_TOKEN_INVALID = 4401
WS_REASON_TOKEN_INVALID = "TOKEN_INVALID"
DEFAULT_INTERVAL_MS = 25_000


@dataclass(frozen=True, slots=True)
class PushRecheckConfig:
    """YUDAO_PUSH_RECHECK_INTERVAL（WebSocket 与 SSE，默认 25 秒）；WebSocket 另认
    YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL（设置时优先，公共 E2E 的 ws_support 读它）。毫秒，至少 1。"""

    websocket_interval_ms: int = DEFAULT_INTERVAL_MS
    sse_interval_ms: int = DEFAULT_INTERVAL_MS


class PushCredentialRecheck:
    def __init__(
        self,
        backend: SecurityBackend,
        websockets: SessionManager,
        sse: SseManager | None,
        config: PushRecheckConfig,
    ) -> None:
        self._backend = backend
        self._websockets = websockets
        self._sse = sse
        self._config = config
        self._tasks: list[asyncio.Task[None]] = []

    def start(self) -> None:
        """启动复核（应用启动时，在事件循环里调用）。"""
        if self._tasks:
            return
        self._tasks.append(
            asyncio.create_task(
                _loop(self._config.websocket_interval_ms, self.recheck_websockets), name="push-recheck-websocket"
            )
        )
        if self._sse is not None:
            self._tasks.append(
                asyncio.create_task(_loop(self._config.sse_interval_ms, self.recheck_sse), name="push-recheck-sse")
            )

    async def shutdown(self) -> None:
        tasks, self._tasks = self._tasks, []
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def recheck_websockets(self) -> None:
        """复核一轮 WebSocket 会话；已在关闭中的跳过。"""
        for session in self._websockets.all():
            if session.closing or not session.token or await self._valid(session.token, session.id):
                continue
            logger.info(
                "推送连接的令牌已失效，关闭连接",
                extra={"kind": "WebSocket", "connection": session.id, "userId": session.user_id},
            )
            self._websockets.remove(session)
            await session.close(CLOSE_TOKEN_INVALID, WS_REASON_TOKEN_INVALID)

    async def recheck_sse(self) -> None:
        """复核一轮 SSE 连接；已关闭或没有记录令牌（单测构造）的跳过。"""
        if self._sse is None:
            return
        for connection in self._sse.all():
            if connection.closed or not connection.token or await self._valid(connection.token, connection.id):
                continue
            logger.info(
                "推送连接的令牌已失效，关闭连接",
                extra={"kind": "SSE", "connection": connection.id, "userId": connection.user_id},
            )
            await self._sse.close(connection, REASON_TOKEN_INVALID)

    async def _valid(self, token: str, connection_id: str) -> bool:
        """令牌仍有效，或复核出错（保留连接）时返回 True。"""
        try:
            return await self._backend.check_access_token(token) is not None
        except ServiceException:
            return False
        except Exception as error:
            logger.warning(
                "复核推送连接的令牌失败，保留连接",
                extra={"connection": connection_id, "errorType": type(error).__name__},
            )
            return True


async def _loop(interval_ms: int, round_: Callable[[], Awaitable[None]]) -> None:
    while True:
        await asyncio.sleep(interval_ms / 1000)
        try:
            await round_()
        except Exception:
            logger.exception("推送连接的凭据复核异常")
