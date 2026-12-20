"""framework.sse：帧的写法、时长配置、连接登记与顶替、按租户投递、关闭与心跳（规则同 Go 参照
`internal/framework/sse`）。不连库，连接的写出用内存记录。"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest

from app.config import ConfigError, load_config
from app.framework.sse.close_reason import REASON_CLIENT_CLOSE
from app.framework.sse.encoder import (
    SseMessage,
    encode_close,
    encode_connected,
    encode_heartbeat,
    encode_message,
    is_blank,
)
from app.framework.sse.handler import SseConfig, SseHandler, parse_duration_millis
from app.framework.sse.manager import Connection, Manager, SendResult
from app.framework.sse.sender import SseSender

BASE_ENV = {"YUDAO_DATABASE_URL": "mysql://u:p@127.0.0.1:3306/db", "YUDAO_REDIS_URL": "redis://127.0.0.1:6379/0"}


def message(message_type: str | None, content: str | None = "{}", event_id: str = "e1") -> SseMessage:
    return SseMessage("", 2, None, message_type, content, event_id, 1, 1700000000000)


def test_encode_message() -> None:
    frame = encode_message(message("demo\r\n-x", '{"a":"<\\n>"}')).decode()
    assert frame == (
        "event:demo-x\nid:e1\n"
        'data:{"type":"demo\\r\\n-x","content":"{\\"a\\":\\"<\\\\n>\\"}","eventId":"e1","timestamp":1700000000000}\n\n'
    )
    # 类型为 null 或去掉 CR/LF 后是空白：event 为 message；事件编号为空时不写 id 行
    assert encode_message(message(None, None, "")).decode().startswith('event:message\ndata:{"type":null,')
    assert encode_message(message(" " + chr(0x3000) + "\r\n")).decode().startswith("event:message\nid:e1\n")


def test_encode_control_frames() -> None:
    assert encode_connected("sse:x", 25000, 5000, 7).decode() == (
        'retry:5000\nevent:connected\ndata:{"connectionId":"sse:x","heartbeatInterval":25000,'
        '"retryInterval":5000,"serverTime":7}\n\n'
    )
    assert encode_close(REASON_CLIENT_CLOSE).decode() == (
        'event:close\ndata:{"reason":"CLIENT_CLOSE","reconnect":false,"message":"客户端主动关闭"}\n\n'
    )
    assert encode_heartbeat(42) == b":ping 42\n\n"


def test_is_blank() -> None:
    assert is_blank("")
    # 普通空白、全角空格、BOM、蒙古文元音分隔符、文件分隔符
    assert is_blank(" \t" + chr(0x3000) + chr(0xFEFF) + chr(0x180E) + "\x1c")
    assert not is_blank(" a ")
    # 零宽空格不算空白
    assert not is_blank(chr(0x200B))


@pytest.mark.parametrize(
    ("text", "millis"),
    [
        ("25000", 25000),
        ("+5", 5),
        ("1s", 1000),
        ("500ms", 500),
        ("1m30s", 90000),
        ("1.5s", 1500),
        (".5s", 500),
        ("1500us", 1),
        ("2h", 7_200_000),
        ("0", 0),
        ("-1s", -1000),
        ("500us", 0),
    ],
)
def test_parse_duration(text: str, millis: int) -> None:
    assert parse_duration_millis(text) == millis


@pytest.mark.parametrize("text", ["", "s", "1x", "1 s", "PT25S", ".s", "1s 2s", "+"])
def test_parse_duration_rejects(text: str) -> None:
    with pytest.raises(ValueError):
        parse_duration_millis(text)


def test_config_defaults_and_validation() -> None:
    config = load_config(BASE_ENV).sse
    assert config == SseConfig()
    assert (config.enable, config.heartbeat_interval_ms, config.emitter_timeout_ms) == (False, 25000, 1_800_000)
    enabled = load_config({**BASE_ENV, "YUDAO_SSE_ENABLE": "true", "YUDAO_SSE_HEARTBEAT_INTERVAL": "1s"}).sse
    assert (enabled.enable, enabled.heartbeat_interval_ms) == (True, 1000)
    for name, value, message_text in [
        ("YUDAO_SSE_HEARTBEAT_INTERVAL", "500us", "SSE 的心跳间隔必须大于 0（至少 1ms）"),
        ("YUDAO_SSE_SEND_TIMEOUT", "0", "SSE 的发送超时时间必须大于 0（至少 1ms）"),
        ("YUDAO_SSE_RETRY_INTERVAL", "5 s", "YUDAO_SSE_RETRY_INTERVAL 不是有效的时长（如 25s、500ms 或毫秒整数）"),
        ("YUDAO_SSE_MAX_SEND_FAILURES", "0", "SSE 的最大连续失败次数不能小于 1"),
        ("YUDAO_SSE_MAX_SEND_FAILURES", "x", "YUDAO_SSE_MAX_SEND_FAILURES 只能是整数"),
        ("YUDAO_SSE_ENABLE", "maybe", "YUDAO_SSE_ENABLE 只能是 true 或 false"),
    ]:
        with pytest.raises(ConfigError) as caught:
            load_config({**BASE_ENV, name: value})
        assert str(caught.value) == message_text, name


class Recorder:
    def __init__(self, fail: bool = False, block: asyncio.Event | None = None) -> None:
        self.frames: list[str] = []
        self.fail = fail
        self.block = block

    async def __call__(self, frame: bytes) -> None:
        if self.block is not None:
            await self.block.wait()
        if self.fail:
            raise OSError("断开")
        self.frames.append(frame.decode())


def connection(
    recorder: Recorder,
    *,
    tenant_id: int = 1,
    user_id: int = 10,
    client_id: str = "",
    expires_time: datetime | None = None,
    write_timeout: float = 1.0,
) -> Connection:
    return Connection(
        tenant_id=tenant_id,
        user_type=2,
        user_id=user_id,
        client_id=client_id,
        expires_time=expires_time,
        writer=recorder,
        write_timeout=write_timeout,
    )


async def test_register_replaces_same_client_id() -> None:
    manager = Manager(0.5)
    first_out, other_out, fresh_out = Recorder(), Recorder(), Recorder()
    first = connection(first_out, client_id="tab")
    other = connection(other_out, client_id="other")
    assert await manager.register(first) and await manager.register(other)
    fresh = connection(fresh_out, client_id="tab")
    assert await manager.register(fresh)
    assert first.closed and first.completed and manager.get(first.id) is None
    assert first_out.frames == [encode_close_text("REPLACED", "同一客户端重新连接，旧连接被替换")]
    assert [c.id for c in manager.user_connections(1, 2, 10)] == [other.id, fresh.id]
    # 不带 clientId 的连接不顶替
    plain = connection(Recorder())
    assert await manager.register(plain) and not other.closed


def encode_close_text(reason: str, text: str) -> str:
    return (
        "event:close\ndata:"
        + json.dumps({"reason": reason, "reconnect": False, "message": text}, ensure_ascii=False, separators=(",", ":"))
        + "\n\n"
    )


async def test_sender_filters_by_tenant_and_user() -> None:
    manager = Manager(0.5)
    sender = SseSender(manager, 0.5, 3)
    a_out, b_out, c_out = Recorder(), Recorder(), Recorder()
    a, b = connection(a_out, user_id=10), connection(b_out, user_id=11)
    c = connection(c_out, tenant_id=2, user_id=10)
    for item in (a, b, c):
        assert await manager.register(item)
    single = await sender.send(1, "", 2, 11, "demo", "x")
    assert [len(a_out.frames), len(b_out.frames), len(c_out.frames)] == [0, 1, 0]
    assert json.loads(b_out.frames[0].split("data:")[1])["eventId"] == single
    await sender.send_object_to_user_type(1, 2, "notice-push", {"id": 1})
    assert [len(a_out.frames), len(b_out.frames), len(c_out.frames)] == [1, 2, 0]
    # 不带租户：不按租户过滤
    await sender.send(None, "", 2, 10, "demo", "x")
    assert [len(a_out.frames), len(c_out.frames)] == [2, 1]
    # 指定连接时，连接不属于消息租户则不投递
    await sender.send(2, a.id, None, None, "demo", "x")
    assert len(a_out.frames) == 2
    await sender.send(1, a.id, None, None, "demo", "x")
    assert len(a_out.frames) == 3


async def test_send_failure_and_lock_timeout() -> None:
    manager = Manager(0.05)
    sender = SseSender(manager, 0.05, 2)
    broken = connection(Recorder(fail=True))
    assert await manager.register(broken)
    await sender.send(1, "", 2, 10, "demo", "x")
    assert broken.closed and manager.get(broken.id) is None
    # 发送锁被占住：跳过并计失败次数，达到上限后移除
    busy = connection(Recorder())
    assert await manager.register(busy)
    await busy.lock.acquire()
    await sender.send(1, "", 2, 10, "demo", "x")
    assert (busy.failures, busy.closed) == (1, False)
    await sender.send(1, "", 2, 10, "demo", "x")
    assert (busy.failures, busy.closed) == (2, True)
    busy.lock.release()
    # 写出超时按失败
    stuck = connection(Recorder(block=asyncio.Event()), write_timeout=0.05)
    assert await stuck.send(b"x", 0.05) is SendResult.FAILED


async def test_close_and_shutdown() -> None:
    manager = Manager(0.5)
    out = Recorder()
    item = connection(out)
    assert await manager.register(item)
    await manager.close(item, REASON_CLIENT_CLOSE)
    await manager.close(item, REASON_CLIENT_CLOSE)
    assert out.frames == [encode_close(REASON_CLIENT_CLOSE).decode()]
    assert await item.send(b"x", 0.5) is SendResult.FAILED
    other_out = Recorder()
    assert await manager.register(connection(other_out))
    await manager.shutdown()
    assert other_out.frames == [
        encode_close_text("SHUTDOWN", "服务端停机，请重连其它节点").replace('"reconnect":false', '"reconnect":true')
    ]
    assert not await manager.register(connection(Recorder()))


async def test_heartbeat() -> None:
    config = SseConfig(enable=True, heartbeat_interval_ms=1000)
    manager = Manager(0.5)
    handler = SseHandler(manager, config, SseSender(manager, 0.5, 3))
    alive_out, expired_out, zombie_out = Recorder(), Recorder(), Recorder()
    alive = connection(alive_out, expires_time=datetime.now(UTC) + timedelta(hours=1))
    expired = connection(expired_out, expires_time=datetime.now(UTC) - timedelta(seconds=1))
    zombie = connection(zombie_out)
    zombie.last_active -= 3001
    for item in (alive, expired, zombie):
        assert await manager.register(item)
    await handler.heartbeat()
    assert alive_out.frames[0].startswith(":ping ") and not alive.closed
    assert expired_out.frames == [encode_close_text("TOKEN_INVALID", "访问令牌已失效，请重新登录")]
    assert zombie_out.frames == [] and zombie.closed
    assert [c.id for c in manager.all()] == [alive.id]


async def test_serve_stream_and_close() -> None:
    """响应头、connected 事件、业务事件与 close 事件依次写出，结束时发最后一个空块。"""
    config = SseConfig(enable=True)
    manager = Manager(0.5)
    sender = SseSender(manager, 0.5, 3)
    handler = SseHandler(manager, config, sender)
    sent: list[dict[str, object]] = []
    disconnected = asyncio.Event()
    established = asyncio.Event()

    async def send(msg: dict[str, object]) -> None:
        sent.append(msg)
        if len(sent) >= 2:
            established.set()

    async def receive() -> dict[str, object]:
        await disconnected.wait()
        return {"type": "http.disconnect"}

    from app.framework.security import LoginUser

    user = LoginUser(id=10, user_type=2, tenant_id=1, expires_time=datetime.now(UTC) + timedelta(hours=1))
    task = asyncio.create_task(handler.serve(user, "", None, receive, send))  # type: ignore[arg-type]
    await asyncio.wait_for(established.wait(), 1)
    start = sent[0]
    assert start["status"] == 200
    assert dict(start["headers"]) == {  # type: ignore[call-overload]
        b"content-type": b"text/event-stream;charset=UTF-8",
        b"cache-control": b"no-cache, no-transform",
        b"x-accel-buffering": b"no",
        b"connection": b"keep-alive",
    }
    connected = sent[1]["body"].decode()  # type: ignore[attr-defined]
    assert connected.startswith("retry:5000\nevent:connected\ndata:")
    (item,) = manager.all()
    await sender.send(1, "", 2, 10, "demo", "x")
    await manager.close(item, REASON_CLIENT_CLOSE)
    await asyncio.wait_for(task, 1)
    bodies = [msg["body"] for msg in sent[1:]]
    assert bodies[2] == encode_close(REASON_CLIENT_CLOSE)
    assert sent[-1] == {"type": "http.response.body", "body": b"", "more_body": False}


async def test_serve_disconnect_removes_connection() -> None:
    manager = Manager(0.5)
    handler = SseHandler(manager, SseConfig(enable=True), SseSender(manager, 0.5, 3))

    async def send(msg: dict[str, object]) -> None:
        return None

    async def receive() -> dict[str, object]:
        return {"type": "http.disconnect"}

    from app.framework.security import LoginUser

    user = LoginUser(id=10, user_type=2, tenant_id=1, expires_time=datetime.now(UTC) + timedelta(hours=1))
    await asyncio.wait_for(handler.serve(user, "", None, receive, send), 1)  # type: ignore[arg-type]
    assert manager.all() == []
