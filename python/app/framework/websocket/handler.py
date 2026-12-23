"""`/infra/ws` 的握手与消息处理（WebSocketHttpRequestHandler、LoginUserHandshakeInterceptor、
WebSocketSessionHandlerDecorator、JsonWebSocketMessageHandler）。

握手按 Java 的顺序：LoginUserHandshakeInterceptor 取不到登录用户时不升级（拦截器返回 false，响应 200、无响应体）；之后按
Spring 6.2.19 `AbstractHandshakeHandler#doHandshake` 校验方法、Upgrade、Connection、Sec-WebSocket-Key 与版本。Uvicorn
只把通过这些校验的请求交给 WebSocket 协议（`HandshakeH11Protocol`），其余照常作为 HTTP 请求到 `/infra/ws` 的 HTTP 路由，
由这里按 Spring 的状态码与文案回应。
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import parse_qsl

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import Response
from starlette.websockets import WebSocket
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.protocols.websockets.wsproto_impl import WSProtocol
from wsproto import events as ws_events
from wsproto.connection import ConnectionState

from app.framework.common.exception import ServiceException
from app.framework.common.util.text import utf16_length
from app.framework.security import TOKEN_HEADER, TOKEN_PARAMETER, LoginUser, SecurityBackend, obtain_authorization
from app.framework.web.body import FieldType, decode_object
from app.framework.web.firewall import rejects_target
from app.framework.web.security import authenticate
from app.framework.websocket.session import CLOSE_GOING_AWAY, CLOSE_REPLACED, CLOSE_WAIT, Session, SessionManager

logger = logging.getLogger(__name__)

# 连接地址（yudao.websocket.path），不在 /admin-api 下，不过租户守卫
PATH = "/infra/ws"
# 文本消息的上限：Tomcat 的 maxTextMessageBufferSize 默认 8192 个字符（UTF-16 码元），超出时以 1009 关闭
MAX_TEXT_CHARS = 8192
# 读取的字节上限（Uvicorn ws_max_size）：之内的文本按 UTF-16 码元数判断（8192 个码元最多 24576 字节）
MAX_FRAME_BYTES = 64 << 10
SUPPORTED_VERSION = "13"
# Tomcat 10.1.55 LocalStrings 里的关闭原因
REASON_TEXT_TOO_BIG = (
    "The decoded text message was too big for the output buffer and the endpoint does not support partial messages"
)
REASON_BINARY_REFUSED = "Binary messages not supported"
REASON_INVALID_UTF8 = (
    "A WebSocket text frame was received that could not be decoded to UTF-8 because it contained invalid byte sequences"
)
CLOSE_UNSUPPORTED_DATA = 1003
CLOSE_INVALID_PAYLOAD = 1007
CLOSE_MESSAGE_TOO_BIG = 1009

_CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_ENVELOPE_FIELDS = {"type": FieldType.STRING, "content": FieldType.STRING}

Headers = Sequence[tuple[bytes, bytes]]


class Listener(Protocol):
    """按消息类型处理客户端发来的消息（WebSocketMessageListener）。content 是信封里的 content 原文。"""

    @property
    def message_type(self) -> str: ...

    async def on_message(self, session: Session, content: str | None) -> None: ...


@dataclass(frozen=True, slots=True)
class Rejection:
    status: int
    body: bytes = b""
    headers: tuple[tuple[bytes, bytes], ...] = ()


def _values(headers: Headers, name: bytes) -> list[str]:
    return [value.decode("latin-1") for key, value in headers if key.lower() == name]


def handshake_rejection(method: str, headers: Headers) -> Rejection | None:
    """AbstractHandshakeHandler#doHandshake 的前置校验，通过时返回 None。"""
    if method != "GET":
        # Set.of(GET, CONNECT) 的迭代顺序随 JVM 而定，这里固定为 GET,CONNECT（同 Go）
        return Rejection(405, headers=((b"allow", b"GET,CONNECT"),))
    upgrade = _values(headers, b"upgrade")
    if not upgrade or upgrade[0].lower() != "websocket":
        return Rejection(400, b'Can "Upgrade" only to "WebSocket".')
    # HttpHeaders#getConnection 按逗号拆分、去空白后，含 `Upgrade` 或 `upgrade`（区分大小写）
    tokens = [token.strip() for value in _values(headers, b"connection") for token in value.split(",")]
    if "Upgrade" not in tokens and "upgrade" not in tokens:
        return Rejection(400, b'"Connection" must be "upgrade".')
    if not _values(headers, b"sec-websocket-key"):
        return Rejection(400)
    version = _values(headers, b"sec-websocket-version")
    if not version or version[0] != SUPPORTED_VERSION:
        return Rejection(426, headers=((b"sec-websocket-version", SUPPORTED_VERSION.encode()),))
    return None


class HandshakeH11Protocol(H11Protocol):
    """只把地址通过请求防火墙、且通过 Spring 握手校验的升级请求交给 WebSocket 协议；其余照常作为 HTTP 请求交给应用：地址
    被拒绝的由 `HttpFirewallMiddleware` 回应，方法、Upgrade、Connection、版本不对的由 `/infra/ws` 的 HTTP 路由回应（否则
    wsproto 会先按自己的规则拒绝）。"""

    def _should_upgrade(self) -> bool:
        if not super()._should_upgrade() or rejects_target(self.scope["raw_path"], self.scope["query_string"]):
            return False
        return handshake_rejection(self.scope["method"], self.headers) is None


class TomcatWSProtocol(WSProtocol):
    """wsproto 解析失败（ParseFailed，如文本帧不是合法 UTF-8）时 `events()` 产出一个 CloseConnection，但连接状态仍是
    OPEN，Uvicorn 只在 REMOTE_CLOSING 时回关闭帧，于是不发关闭帧直接断开。这里按 Tomcat 10.1 WsFrameBase 回关闭帧再
    断开：非法 UTF-8 为 1007 与 LocalStrings 的原因，其它解析失败沿用 wsproto 的关闭码与原因。"""

    def handle_close(self, event: ws_events.CloseConnection) -> None:
        if self.close_sent or self.conn.state != ConnectionState.OPEN:
            super().handle_close(event)
            return
        reason = REASON_INVALID_UTF8 if event.code == CLOSE_INVALID_PAYLOAD else event.reason
        self.close_sent = True
        self.queue.put_nowait({"type": "websocket.disconnect", "code": event.code, "reason": reason})
        if not self.transport.is_closing():
            self.transport.write(self.conn.send(ws_events.CloseConnection(code=event.code, reason=reason)))
            self.transport.close()


def _status_response(rejection: Rejection) -> Response:
    """只写状态码与可选的纯文本（Spring 直接写响应体，不设 Content-Type；没有 media_type 时 Starlette 也不写）。"""
    response = Response(content=rejection.body, status_code=rejection.status)
    response.raw_headers.extend(rejection.headers)
    return response


async def _websocket_user(websocket: WebSocket) -> tuple[LoginUser, str] | None:
    """TokenAuthenticationFilter：`Authorization` 请求头优先，为空再取第一个 `token` 参数；令牌无效按匿名。返回登录
    用户与令牌（凭据复核用）。"""
    header = websocket.headers.get(TOKEN_HEADER)
    parameter = None
    if not header:
        pairs = parse_qsl(websocket.url.query, keep_blank_values=True)
        parameter = next((value for key, value in pairs if key == TOKEN_PARAMETER), None)
    token = obtain_authorization(header, parameter)
    if not token:
        return None
    backend: SecurityBackend = websocket.app.state.security_backend
    try:
        user = await backend.check_access_token(token)
    except ServiceException:
        return None
    return (user, token) if user is not None else None


class WebSocketHandler:
    def __init__(self, manager: SessionManager, listeners: Sequence[Listener] = ()) -> None:
        self.manager = manager
        # 同一类型有多个监听时后登记的生效（Java 按类型放进 HashMap）
        self.listeners = {listener.message_type: listener for listener in listeners}

    def register(self, app: FastAPI) -> None:
        """Spring 的 WebSocket 处理器按路径匹配、不限方法，Spring Security 对这个路径整体放行，所以所有方法都进
        握手处理。"""
        app.add_api_route(
            PATH,
            self._http_handshake,
            methods=["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
            include_in_schema=False,
        )
        app.add_api_websocket_route(PATH, self._websocket)

    async def shutdown(self) -> None:
        """停止服务时关闭全部会话（1001）。"""
        await asyncio.gather(*(session.close(CLOSE_GOING_AWAY) for session in self.manager.all()))

    async def _http_handshake(self, request: Request) -> Response:
        context = await authenticate(request)
        if context.user is None:
            return _status_response(Rejection(200))
        rejection = handshake_rejection(request.method, request.headers.raw)
        if rejection is None:
            # 通过校验却没有被升级（服务端没有走 HandshakeH11Protocol）：与升级失败一样只回状态码
            logger.warning("WebSocket 握手没有被升级", extra={"path": request.url.path})
            rejection = Rejection(400)
        return _status_response(rejection)

    async def _websocket(self, websocket: WebSocket) -> None:
        authenticated = await _websocket_user(websocket)
        if authenticated is None:
            await websocket.send_denial_response(_status_response(Rejection(200)))
            return
        user, token = authenticated
        client_id = ""
        values = [v for k, v in parse_qsl(websocket.url.query, keep_blank_values=True) if k == "clientId"]
        if values and _CLIENT_ID.fullmatch(values[0]):
            client_id = values[0]
        await websocket.accept()
        session = Session(uuid.uuid4().hex, websocket, user.visiting(None), client_id, token)
        await self._close_replaced(session)
        self.manager.add(session)
        try:
            await self._read_loop(session)
        finally:
            self.manager.remove(session)

    async def _close_replaced(self, session: Session) -> None:
        """同一用户、同一 clientId、同一租户的旧会话先移除，再以 4001 REPLACED 关闭。"""
        if not session.client_id:
            return
        for old in self.manager.user_sessions(session.user_type, session.user_id):
            if old.client_id != session.client_id or old.tenant_id != session.tenant_id:
                continue
            self.manager.remove(old)
            await old.close(CLOSE_REPLACED, "REPLACED")

    async def _read_loop(self, session: Session) -> None:
        websocket = session.websocket
        while True:
            try:
                if session.closing:
                    message = await asyncio.wait_for(websocket.receive(), CLOSE_WAIT)
                else:
                    message = await websocket.receive()
            except (TimeoutError, RuntimeError):
                return
            if message["type"] == "websocket.disconnect":
                return
            if session.closing:
                continue
            if message.get("bytes") is not None:
                # TextWebSocketHandler#handleBinaryMessage
                await session.close(CLOSE_UNSUPPORTED_DATA, REASON_BINARY_REFUSED)
                continue
            text = message.get("text")
            if text is None:
                continue
            if utf16_length(text) > MAX_TEXT_CHARS:
                await session.close(CLOSE_MESSAGE_TOO_BIG, REASON_TEXT_TOO_BIG)
                continue
            await self._handle_text(session, text)

    async def _handle_text(self, session: Session, text: str) -> None:
        """JsonWebSocketMessageHandler#handleTextMessage：空消息跳过；`ping` 回 `pong`；其余按 {type, content} 解析后
        交给对应类型的监听。解析失败、类型为空、没有监听都只记日志，连接保持、不回包。"""
        if not text:
            return
        if text == "ping":
            try:
                await session.send_text("pong")
            except Exception as error:
                logger.error(
                    "WebSocket 回复 pong 失败", extra={"session": session.id, "errorType": type(error).__name__}
                )
            return
        try:
            envelope = decode_object(text.encode("utf-8"), _ENVELOPE_FIELDS)
        except (ServiceException, ValueError) as error:
            logger.error("WebSocket 消息解析失败", extra={"session": session.id, "errorType": type(error).__name__})
            return
        message_type = envelope.get("type")
        if not message_type:
            logger.error("WebSocket 消息类型为空", extra={"session": session.id})
            return
        listener = self.listeners.get(message_type)
        if listener is None:
            logger.error("WebSocket 消息没有对应的监听", extra={"session": session.id, "type": message_type})
            return
        try:
            await listener.on_message(session, envelope.get("content"))
        except Exception:
            logger.exception("WebSocket 消息处理异常", extra={"session": session.id, "type": message_type})
