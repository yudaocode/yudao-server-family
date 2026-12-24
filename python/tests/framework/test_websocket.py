"""framework.websocket：握手前置校验、会话登记、按租户投递、消息分发与 clientId 顶替（规则同 Go 参照
`internal/framework/websocket`）。不连网络，WebSocket 的写出用内存记录。"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest
import uvicorn
from starlette.types import Receive, Scope, Send
from uvicorn.server import ServerState

from app.framework.common.enums import USER_TYPE_ADMIN
from app.framework.security import LoginUser
from app.framework.web.firewall import ConnectorMiddleware, HttpFirewallMiddleware
from app.framework.websocket.handler import (
    CLOSE_MESSAGE_TOO_BIG,
    CLOSE_UNSUPPORTED_DATA,
    MAX_TEXT_CHARS,
    HandshakeH11Protocol,
    Rejection,
    TomcatWSProtocol,
    WebSocketHandler,
    handshake_rejection,
)
from app.framework.websocket.sender import WebSocketSender
from app.framework.websocket.session import CLOSE_REPLACED, Session, SessionManager
from app.infra.websocket.demo import DemoListener

GOOD = [
    (b"upgrade", b"websocket"),
    (b"connection", b"keep-alive, Upgrade"),
    (b"sec-websocket-key", b"dGhlIHNhbXBsZSBub25jZQ=="),
    (b"sec-websocket-version", b"13"),
]


def headers(**overrides: str | None) -> list[tuple[bytes, bytes]]:
    result = []
    for key, value in GOOD:
        name = key.decode().replace("-", "_")
        if name in overrides:
            if overrides[name] is None:
                continue
            value = overrides[name].encode()  # type: ignore[union-attr]
        result.append((key, value))
    return result


def test_handshake_accepts_spring_compatible_request() -> None:
    assert handshake_rejection("GET", headers()) is None
    # Upgrade 不区分大小写；Connection 只认 Upgrade 或 upgrade
    assert handshake_rejection("GET", headers(upgrade="WebSocket", connection="upgrade")) is None


def test_handshake_rejections_follow_spring_order() -> None:
    assert handshake_rejection("POST", []) == Rejection(405, headers=((b"allow", b"GET,CONNECT"),))
    assert handshake_rejection("GET", headers(upgrade=None)) == Rejection(400, b'Can "Upgrade" only to "WebSocket".')
    assert handshake_rejection("GET", headers(upgrade="h2c")) == Rejection(400, b'Can "Upgrade" only to "WebSocket".')
    connection = Rejection(400, b'"Connection" must be "upgrade".')
    assert handshake_rejection("GET", headers(connection="keep-alive")) == connection
    # 区分大小写：UPGRADE 不算
    assert handshake_rejection("GET", headers(connection="UPGRADE")) == connection
    assert handshake_rejection("GET", headers(sec_websocket_key=None)) == Rejection(400)
    upgrade_required = Rejection(426, headers=((b"sec-websocket-version", b"13"),))
    assert handshake_rejection("GET", headers(sec_websocket_version="8")) == upgrade_required
    assert handshake_rejection("GET", headers(sec_websocket_version=None)) == upgrade_required


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        (b"/infra/ws?token=a//b", b"websocket"),
        (b"/infra%2Fws", b"400"),
        (b"//infra/ws", b"400"),
        (b"/infra/./ws", b"400"),
        (b"/infra/ws%ff", b"400"),
        (b"/infra/ws?token=[a]", b"400"),
    ],
)
async def test_upgrade_path_passes_firewall(target: bytes, expected: bytes) -> None:
    """升级请求的地址同样先过请求防火墙（Java 带升级头实跑，与普通请求的结果逐条相同）。"""

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        assert scope["type"] == "websocket"
        await receive()
        await send({"type": "websocket.accept"})
        await send({"type": "websocket.close", "code": 1000, "reason": "websocket"})

    guarded = ConnectorMiddleware(HttpFirewallMiddleware(app))
    config = uvicorn.Config(guarded, http=HandshakeH11Protocol, ws=TomcatWSProtocol, lifespan="off", log_config=None)
    config.load()
    state = ServerState()
    server = await asyncio.get_running_loop().create_server(
        lambda: HandshakeH11Protocol(config=config, server_state=state, app_state={}), "127.0.0.1", 0
    )
    async with server:
        reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname())
        lines = [b"GET " + target + b" HTTP/1.1", b"host: localhost", *(b": ".join(item) for item in GOOD), b"", b""]
        writer.write(b"\r\n".join(lines))
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        assert head[9:12] == (b"101" if expected == b"websocket" else expected)
        if expected == b"websocket":
            assert (await asyncio.wait_for(reader.readexactly(13), 10)).endswith(expected)
        writer.close()
        await writer.wait_closed()


class FakeWebSocket:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[str] = []
        self.closed: list[tuple[int, str]] = []
        self.fail = fail

    async def send_text(self, text: str) -> None:
        if self.fail:
            raise OSError("broken")
        self.sent.append(text)

    async def close(self, code: int, reason: str = "") -> None:
        self.closed.append((code, reason))


def user(user_id: int, tenant_id: int = 1, user_type: int = USER_TYPE_ADMIN) -> LoginUser:
    return LoginUser(user_id, user_type, tenant_id, datetime(2099, 1, 1, tzinfo=UTC))


def session(session_id: str, login: LoginUser, client_id: str = "", fail: bool = False) -> Session:
    return Session(session_id, FakeWebSocket(fail), login, client_id)  # type: ignore[arg-type]


def ws(item: Session) -> FakeWebSocket:
    fake = item.websocket
    assert isinstance(fake, FakeWebSocket)
    return fake


def test_session_manager_indexes() -> None:
    manager = SessionManager()
    a, b, c = session("a", user(1)), session("b", user(1)), session("c", user(2, user_type=1))
    for item in (a, b, c):
        manager.add(item)
    assert [s.id for s in manager.user_sessions(USER_TYPE_ADMIN, 1)] == ["a", "b"]
    assert [s.id for s in manager.type_sessions(1)] == ["c"]
    manager.remove(a)
    manager.remove(a)
    assert manager.get("a") is None
    assert [s.id for s in manager.all()] == ["b", "c"]
    manager.remove(b)
    assert manager.user_sessions(USER_TYPE_ADMIN, 1) == []


async def test_sender_filters_tenant_and_skips_failures() -> None:
    manager = SessionManager()
    same, other, broken = session("a", user(1)), session("b", user(2, tenant_id=2)), session("c", user(3), fail=True)
    for item in (same, other, broken):
        manager.add(item)
    sender = WebSocketSender(manager)
    await sender.send_object_to_user_type(1, USER_TYPE_ADMIN, "notice-push", {"id": 1, "big": 2**60})
    assert [json.loads(text) for text in ws(same).sent] == [
        {"type": "notice-push", "content": '{"id":1,"big":"1152921504606846976"}'}
    ]
    assert ws(other).sent == []
    # 发送失败的会话标记为关闭，之后跳过
    assert broken.closing
    await sender.send_object(2, USER_TYPE_ADMIN, 2, "x", {})
    assert len(ws(other).sent) == 1
    await sender.send_object(1, USER_TYPE_ADMIN, 2, "x", {})
    assert len(ws(other).sent) == 1


async def test_session_close_only_once() -> None:
    item = session("a", user(1))
    await item.close(CLOSE_REPLACED, "REPLACED")
    await item.close(1001)
    assert ws(item).closed == [(CLOSE_REPLACED, "REPLACED")]


class Recorder:
    message_type = "demo"

    def __init__(self) -> None:
        self.received: list[str | None] = []

    async def on_message(self, item: Session, content: str | None) -> None:
        self.received.append(content)


async def test_handle_text_dispatch() -> None:
    recorder = Recorder()
    handler = WebSocketHandler(SessionManager(), [recorder])
    item = session("a", user(1))
    await handler._handle_text(item, "ping")
    assert ws(item).sent == ["pong"]
    for text in ("", "{", "[]", '{"type":""}', '{"type":"other"}', '{"type":1}'):
        await handler._handle_text(item, text)
    assert recorder.received == []
    await handler._handle_text(item, '{"type":"demo","content":"{\\"a\\":1}","extra":true}')
    await handler._handle_text(item, '{"type":"demo"}')
    assert recorder.received == ['{"a":1}', None]
    assert ws(item).sent == ["pong"]


class ScriptedWebSocket(FakeWebSocket):
    def __init__(self, messages: list[dict[str, Any]]) -> None:
        super().__init__()
        self.messages = messages

    async def receive(self) -> dict[str, Any]:
        if not self.messages:
            return {"type": "websocket.disconnect", "code": 1000}
        return self.messages.pop(0)


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ({"type": "websocket.receive", "bytes": b"x"}, CLOSE_UNSUPPORTED_DATA),
        ({"type": "websocket.receive", "text": "a" * (MAX_TEXT_CHARS + 1)}, CLOSE_MESSAGE_TOO_BIG),
        # 补充平面字符按两个 UTF-16 码元计
        ({"type": "websocket.receive", "text": chr(0x1F600) * (MAX_TEXT_CHARS // 2 + 1)}, CLOSE_MESSAGE_TOO_BIG),
    ],
)
async def test_read_loop_closes_on_unsupported_message(message: dict[str, Any], code: int) -> None:
    fake = ScriptedWebSocket([message, {"type": "websocket.receive", "text": "ping"}])
    item = Session("a", fake, user(1), "")  # type: ignore[arg-type]
    await WebSocketHandler(SessionManager())._read_loop(item)
    assert [closed[0] for closed in fake.closed] == [code]
    # 关闭后收到的消息不再处理
    assert fake.sent == []


async def test_read_loop_accepts_max_text() -> None:
    recorder = Recorder()
    prefix, suffix = '{"type":"demo","content":"', '"}'
    text = prefix + "a" * (MAX_TEXT_CHARS - len(prefix) - len(suffix)) + suffix
    assert len(text) == MAX_TEXT_CHARS
    fake = ScriptedWebSocket([{"type": "websocket.receive", "text": text}])
    await WebSocketHandler(SessionManager(), [recorder])._read_loop(Session("a", fake, user(1), ""))  # type: ignore[arg-type]
    assert fake.closed == []
    assert len(recorder.received) == 1


async def test_close_replaced_same_client_and_tenant() -> None:
    manager = SessionManager()
    handler = WebSocketHandler(manager)
    old, other_client, other_tenant = (
        session("a", user(1), "c1"),
        session("b", user(1), "c2"),
        session("c", user(1, 2), "c1"),
    )
    for item in (old, other_client, other_tenant):
        manager.add(item)
    await handler._close_replaced(session("d", user(1), "c1"))
    assert ws(old).closed == [(CLOSE_REPLACED, "REPLACED")]
    assert manager.get("a") is None
    assert ws(other_client).closed == [] and ws(other_tenant).closed == []
    # 没有 clientId 时不顶替
    await handler._close_replaced(session("e", user(1), ""))
    assert ws(other_client).closed == []


async def test_demo_listener() -> None:
    manager = SessionManager()
    sender_session, target, other = session("a", user(1)), session("b", user(2)), session("c", user(3, tenant_id=2))
    for item in (sender_session, target, other):
        manager.add(item)
    listener = DemoListener(WebSocketSender(manager))
    await listener.on_message(sender_session, '{"toUserId":"2","text":"hi"}')
    assert [json.loads(json.loads(text)["content"]) for text in ws(target).sent] == [
        {"fromUserId": 1, "text": "hi", "single": True}
    ]
    assert ws(sender_session).sent == []
    await listener.on_message(sender_session, '{"text":"all"}')
    assert json.loads(json.loads(ws(sender_session).sent[0])["content"]) == {
        "fromUserId": 1,
        "text": "all",
        "single": False,
    }
    assert len(ws(target).sent) == 2 and ws(other).sent == []
    # 内容为空或解析失败只记日志
    await listener.on_message(sender_session, None)
    await listener.on_message(sender_session, "{")
    assert len(ws(target).sent) == 2
