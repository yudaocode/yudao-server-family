"""`/infra/sse/connect`、`/infra/sse/close`（framework.sse 的 SseController）与心跳（SseHeartbeatScheduler）。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from dataclasses import dataclass
from datetime import datetime

from fastapi import APIRouter, Depends, FastAPI
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import Message, Receive, Scope, Send

from app.framework.common.exception import FORBIDDEN, ServiceException
from app.framework.security import LoginUser
from app.framework.sse.close_reason import REASON_CLIENT_CLOSE, REASON_TOKEN_INVALID
from app.framework.sse.encoder import encode_connected, encode_heartbeat
from app.framework.sse.manager import Connection, Manager, SendResult, now_millis
from app.framework.sse.sender import SseSender
from app.framework.web.openapi import common_result, query_parameters
from app.framework.web.request import Params
from app.framework.web.result import success
from app.framework.web.security import NonApiGuard, login_user, obtain_token

logger = logging.getLogger(__name__)

# 连接地址前缀（yudao.sse.path 的默认值），不在 /admin-api 下
PATH = "/infra/sse"
# 超过这么多个心跳周期没有成功写出，按僵尸连接移除（SseHeartbeatScheduler）
ZOMBIE_HEARTBEAT_TIMES = 3

_CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


@dataclass(frozen=True, slots=True)
class SseConfig:
    """yudao.sse.*（SseProperties），时长以毫秒计。path 固定为默认值，发送者只有 local。enable 默认 False：关闭时
    没有 /infra/sse 的路由，发送入口什么也不做。"""

    enable: bool = False
    heartbeat_interval_ms: int = 25_000
    emitter_timeout_ms: int = 30 * 60_000
    retry_interval_ms: int = 5_000
    send_timeout_ms: int = 3_000
    max_send_failures: int = 3

    def validate(self) -> None:
        """时长至少 1 毫秒（@DurationMin(millis = 1)），连续失败次数至少 1。"""
        for name, value in (
            ("心跳间隔", self.heartbeat_interval_ms),
            ("连接超时时间", self.emitter_timeout_ms),
            ("重连间隔", self.retry_interval_ms),
            ("发送超时时间", self.send_timeout_ms),
        ):
            if value < 1:
                raise ValueError(f"SSE 的{name}必须大于 0（至少 1ms）")
        if self.max_send_failures < 1:
            raise ValueError("SSE 的最大连续失败次数不能小于 1")

    @property
    def send_timeout(self) -> float:
        return self.send_timeout_ms / 1000


_DURATION_PART = re.compile(r"([0-9]*(?:\.[0-9]*)?)(ns|us|µs|μs|ms|s|m|h)")
_UNIT_NANOS = {
    "ns": 1,
    "us": 1_000,
    "µs": 1_000,
    "μs": 1_000,
    "ms": 1_000_000,
    "s": 1_000_000_000,
    "m": 60_000_000_000,
    "h": 3_600_000_000_000,
}


def parse_duration_millis(text: str) -> int:
    """Spring Boot 的 Duration 绑定（同 Go 参照）：纯数字按毫秒，否则按 Go `time.ParseDuration` 的写法（如 `25s`、
    `500ms`、`1m30s`），换算后按毫秒向零取整。格式不对时 ValueError。"""
    if re.fullmatch(r"[+-]?[0-9]+", text):
        return int(text)
    sign, rest = 1, text
    if rest[:1] in ("+", "-"):
        sign, rest = (-1 if rest[0] == "-" else 1), rest[1:]
    if rest == "0":
        return 0
    if not rest:
        raise ValueError("时长格式不对")
    total, pos = 0, 0
    while pos < len(rest):
        match = _DURATION_PART.match(rest, pos)
        if match is None or match.group(1) in ("", "."):
            raise ValueError("时长格式不对")
        whole, _, fraction = match.group(1).partition(".")
        unit = _UNIT_NANOS[match.group(2)]
        total += int(whole or "0") * unit
        if fraction:
            total += int(fraction) * unit // 10 ** len(fraction)
        pos = match.end()
    millis = total // 1_000_000
    return sign * millis


class SseHandler:
    def __init__(self, manager: Manager, config: SseConfig, sender: SseSender) -> None:
        self.manager = manager
        self.config = config
        self.sender = sender
        self._heartbeat_task: asyncio.Task[None] | None = None

    def register(self, app: FastAPI) -> None:
        """登记在根路由上。两条路由都要求登录（Spring Security 默认规则），不经过 TenantSecurityWebFilter。"""
        router = APIRouter(redirect_slashes=False)
        guard = [Depends(NonApiGuard())]
        router.add_api_route(
            PATH + "/connect",
            self._connect,
            methods=["GET"],
            dependencies=guard,
            response_class=Response,
            openapi_extra={
                "security": [{"Authorization": []}],
                "x-tenant-ignore": True,
                "parameters": query_parameters({"clientId": str | None}),
            },
        )
        router.add_api_route(
            PATH + "/close",
            self._close,
            methods=["POST"],
            dependencies=guard,
            openapi_extra={
                "security": [{"Authorization": []}],
                "x-tenant-ignore": True,
                "parameters": query_parameters({"connectionId": str}),
                "responses": common_result({"type": "boolean"}),
            },
        )
        app.include_router(router)

    def start(self) -> None:
        """启动心跳（应用启动时，在事件循环里调用）。"""
        if self._heartbeat_task is None:
            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop(), name="sse-heartbeat")

    async def shutdown(self) -> None:
        """停止心跳，拒绝新连接，向全部连接发 close SHUTDOWN 并结束响应（SseHeartbeatScheduler#stop）。Java 的
        SmartLifecycle 在 Web 服务优雅停机之前执行；这里由服务停机的第一步调用，否则优雅停机会一直等这些长连接。"""
        task, self._heartbeat_task = self._heartbeat_task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self.manager.shutdown()

    async def _connect(self, request: Request) -> Response:
        """SseController#connect：clientId 不合法 400；停机中 503；否则先写 connected 事件，再保持连接直到被关闭、
        客户端断开或连接超时。"""
        user = login_user(request)
        if user is None:
            raise RuntimeError("SSE 连接没有登录用户")
        client_id = (await Params.of(request)).string("clientId") or ""
        if client_id and not _CLIENT_ID.fullmatch(client_id):
            return _StatusResponse(400)
        token = await obtain_token(request) or ""
        return _SseStream(self, user, client_id, request.headers.get("last-event-id"), token)

    async def _close(self, request: Request) -> Response:
        """SseController#close：连接不在本节点返回 false；不是自己的连接（租户、用户类型、用户编号任一不同）返回
        403；否则发 close CLIENT_CLOSE 后返回 true。"""
        connection_id = (await Params.of(request)).required_string("connectionId")
        connection = self.manager.get(connection_id)
        if connection is None:
            return success(False)
        user = login_user(request)
        assert user is not None
        if (connection.tenant_id, connection.user_type, connection.user_id) != (
            user.tenant_id,
            user.user_type,
            user.id,
        ):
            logger.warning(
                "尝试关闭他人的 SSE 连接",
                extra={"tenantId": user.tenant_id, "userType": user.user_type, "userId": user.id},
            )
            raise ServiceException.of(FORBIDDEN)
        await self.manager.close(connection, REASON_CLIENT_CLOSE)
        return success(True)

    async def serve(
        self,
        user: LoginUser,
        client_id: str,
        last_event_id: str | None,
        receive: Receive,
        send: Send,
        token: str = "",
    ) -> None:
        async def writer(frame: bytes) -> None:
            await send({"type": "http.response.body", "body": frame, "more_body": True})

        connection = Connection(
            tenant_id=user.tenant_id,
            user_type=user.user_type,
            user_id=user.id,
            client_id=client_id,
            expires_time=user.expires_time,
            writer=writer,
            write_timeout=self.config.send_timeout,
            token=token,
        )
        # 建立期间持有发送锁：注册之后投递的业务事件排在 connected 之后（Java 在响应返回前缓存早发的事件）
        async with connection.lock:
            if not await self.manager.register(connection):
                connection.mark_closed()
                connection.complete()
                logger.warning("SSE 连接被拒绝，服务停机中", extra={"user": connection.user_key})
                await _StatusResponse(503).send_to(send)
                return
            headers = [
                (b"content-type", b"text/event-stream;charset=UTF-8"),
                (b"cache-control", b"no-cache, no-transform"),
                (b"x-accel-buffering", b"no"),
                (b"connection", b"keep-alive"),
            ]
            await send({"type": "http.response.start", "status": 200, "headers": headers})
            frame = encode_connected(
                connection.id, self.config.heartbeat_interval_ms, self.config.retry_interval_ms, now_millis()
            )
            try:
                await connection.write(frame)
                established = True
            except (OSError, RuntimeError, TimeoutError):
                established = False
        if established:
            logger.info(
                "SSE 连接已建立",
                extra={
                    "connection": connection.id,
                    "user": connection.user_key,
                    "clientId": client_id,
                    "lastEventId": last_event_id,
                },
            )
        else:
            self.manager.abort(connection)
        await self._hold(connection, receive)
        # 处理器返回后不能再写响应：等正在写出的发送结束，之后的发送都按已结束失败
        async with connection.lock:
            connection.complete()
        with contextlib.suppress(OSError, RuntimeError, TimeoutError):
            await asyncio.wait_for(
                send({"type": "http.response.body", "body": b"", "more_body": False}), self.config.send_timeout
            )

    async def _hold(self, connection: Connection, receive: Receive) -> None:
        """等到连接结束：被关闭（done）、客户端断开或连接超时。"""
        done = asyncio.create_task(connection.done.wait())
        disconnect = asyncio.create_task(_wait_disconnect(receive))
        try:
            finished, _ = await asyncio.wait(
                {done, disconnect},
                timeout=self.config.emitter_timeout_ms / 1000,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for task in (done, disconnect):
                task.cancel()
            await asyncio.gather(done, disconnect, return_exceptions=True)
        if done in finished:
            return
        if disconnect in finished:
            connection.mark_closed()
            self.manager.remove(connection)
            return
        # SseEmitter 超时：onTimeout 里 abort，不发 close 事件
        logger.debug("SSE 连接超时，等待客户端重连", extra={"connection": connection.id})
        self.manager.abort(connection)

    async def _heartbeat_loop(self) -> None:
        """按固定间隔（上一轮结束后再计时，scheduleWithFixedDelay）检查全部连接。"""
        while True:
            await asyncio.sleep(self.config.heartbeat_interval_ms / 1000)
            await self.heartbeat()

    async def heartbeat(self) -> None:
        """SseHeartbeatScheduler#heartbeat：令牌已过期发 close TOKEN_INVALID；超过 3 个周期没有成功写出按僵尸连接
        移除；否则发心跳注释，写出失败移除。"""
        now = now_millis()
        for connection in self.manager.all():
            try:
                await self._heartbeat_one(connection, now)
            except Exception:
                logger.exception("SSE 心跳异常", extra={"connection": connection.id})

    async def _heartbeat_one(self, connection: Connection, now: int) -> None:
        if connection.expires_time is not None and now > _millis(connection.expires_time):
            await self.manager.close(connection, REASON_TOKEN_INVALID)
            return
        if now - connection.last_active > self.config.heartbeat_interval_ms * ZOMBIE_HEARTBEAT_TIMES:
            logger.warning("SSE 连接超过 3 个心跳周期未活跃，清理连接", extra={"connection": connection.id})
            self.manager.abort(connection)
            return
        if await connection.send(encode_heartbeat(now), self.config.send_timeout) is SendResult.FAILED:
            logger.info("SSE 心跳发送失败，移除连接", extra={"connection": connection.id})
            self.manager.abort(connection)


def _millis(value: datetime) -> int:
    return int(value.timestamp() * 1000)


async def _wait_disconnect(receive: Receive) -> None:
    while True:
        message: Message = await receive()
        if message["type"] == "http.disconnect":
            return


class _StatusResponse(Response):
    """`ResponseEntity.status(...).build()`：只有状态码，没有响应体与 Content-Type。"""

    def __init__(self, status: int) -> None:
        super().__init__(status_code=status)

    async def send_to(self, send: Send) -> None:
        await send({"type": "http.response.start", "status": self.status_code, "headers": [(b"content-length", b"0")]})
        await send({"type": "http.response.body", "body": b""})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.send_to(send)


class _SseStream(Response):
    def __init__(
        self, handler: SseHandler, user: LoginUser, client_id: str, last_event_id: str | None, token: str
    ) -> None:
        super().__init__()
        self._handler, self._user, self._client_id, self._last_event_id = handler, user, client_id, last_event_id
        self._token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._handler.serve(self._user, self._client_id, self._last_event_id, receive, send, self._token)
