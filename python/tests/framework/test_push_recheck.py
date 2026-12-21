"""推送连接的凭据复核（家族差异，同 PHP、.NET）：令牌失效时 WebSocket 以 4401 TOKEN_INVALID 关闭、SSE 发 close
TOKEN_INVALID 后结束；复核出错保留连接；配置的两个时长变量。不连库，令牌校验与写出用内存替身。"""

from __future__ import annotations

import asyncio

import pytest

from app.config import ConfigError, load_config
from app.framework.common.exception import UNAUTHORIZED, ServiceException
from app.framework.security import LoginUser
from app.framework.security.push_recheck import (
    CLOSE_TOKEN_INVALID,
    WS_REASON_TOKEN_INVALID,
    PushCredentialRecheck,
    PushRecheckConfig,
)
from app.framework.sse.manager import Manager
from app.framework.websocket.session import Session, SessionManager
from tests.framework.test_sse import BASE_ENV, Recorder, encode_close_text
from tests.framework.test_sse import connection as sse_connection
from tests.framework.test_websocket import FakeWebSocket, user, ws


class FakeBackend:
    """令牌 → 用户；`invalid` 里的令牌按 401，`broken` 里的令牌按数据库故障。"""

    def __init__(self) -> None:
        self.invalid: set[str] = set()
        self.broken: set[str] = set()
        self.checked: list[str] = []

    async def check_access_token(self, token: str) -> LoginUser:
        self.checked.append(token)
        if token in self.broken:
            raise ConnectionError("数据库不可用")
        if token in self.invalid:
            raise ServiceException.of(UNAUTHORIZED)
        return user(1)


def ws_session(session_id: str, token: str) -> Session:
    return Session(session_id, FakeWebSocket(), user(1), "", token)  # type: ignore[arg-type]


async def test_websocket_closed_with_4401_only_when_token_invalid() -> None:
    backend = FakeBackend()
    manager = SessionManager()
    good, bad, broken, anonymous = (
        ws_session("a", "ok"),
        ws_session("b", "gone"),
        ws_session("c", "db"),
        ws_session("d", ""),
    )
    for item in (good, bad, broken, anonymous):
        manager.add(item)
    backend.invalid.add("gone")
    backend.broken.add("db")
    recheck = PushCredentialRecheck(backend, manager, None, PushRecheckConfig())  # type: ignore[arg-type]
    await recheck.recheck_websockets()
    assert ws(bad).closed == [(CLOSE_TOKEN_INVALID, WS_REASON_TOKEN_INVALID)]
    assert (CLOSE_TOKEN_INVALID, WS_REASON_TOKEN_INVALID) == (4401, "TOKEN_INVALID")
    assert manager.get("b") is None and bad.closing
    # 有效、复核出错（保留连接）与没有令牌的会话都不动
    for item in (good, broken, anonymous):
        assert ws(item).closed == [] and manager.get(item.id) is item
    assert sorted(backend.checked) == ["db", "gone", "ok"]
    # 已在关闭中的会话下一轮不再复核
    backend.checked.clear()
    await recheck.recheck_websockets()
    assert "gone" not in backend.checked


async def test_sse_sends_close_token_invalid_then_ends() -> None:
    backend = FakeBackend()
    sse = Manager(0.5)
    good_out, bad_out = Recorder(), Recorder()
    good, bad = sse_connection(good_out), sse_connection(bad_out, user_id=11)
    good.token, bad.token = "ok", "gone"
    assert await sse.register(good) and await sse.register(bad)
    backend.invalid.add("gone")
    recheck = PushCredentialRecheck(backend, SessionManager(), sse, PushRecheckConfig())  # type: ignore[arg-type]
    await recheck.recheck_sse()
    assert bad_out.frames == [encode_close_text("TOKEN_INVALID", "访问令牌已失效，请重新登录")]
    assert bad.closed and sse.get(bad.id) is None
    assert good_out.frames == [] and not good.closed


async def test_loops_run_on_their_own_interval_and_stop() -> None:
    backend = FakeBackend()
    manager = SessionManager()
    session = ws_session("a", "gone")
    manager.add(session)
    backend.invalid.add("gone")
    sse = Manager(0.5)
    out = Recorder()
    connection = sse_connection(out)
    connection.token = "gone"
    assert await sse.register(connection)
    recheck = PushCredentialRecheck(
        backend,  # type: ignore[arg-type]
        manager,
        sse,
        PushRecheckConfig(websocket_interval_ms=10, sse_interval_ms=20),
    )
    recheck.start()
    try:
        for _ in range(200):
            if session.closing and connection.closed:
                break
            await asyncio.sleep(0.01)
    finally:
        await recheck.shutdown()
    assert ws(session).closed == [(4401, "TOKEN_INVALID")]
    assert connection.closed


def test_config_intervals() -> None:
    assert load_config(BASE_ENV).push_recheck == PushRecheckConfig(25_000, 25_000)
    shared = load_config({**BASE_ENV, "YUDAO_PUSH_RECHECK_INTERVAL": "1s"}).push_recheck
    assert shared == PushRecheckConfig(1000, 1000)
    both = load_config(
        {**BASE_ENV, "YUDAO_PUSH_RECHECK_INTERVAL": "2s", "YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL": "500ms"}
    ).push_recheck
    assert both == PushRecheckConfig(500, 2000)


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("YUDAO_PUSH_RECHECK_INTERVAL", "0", "YUDAO_PUSH_RECHECK_INTERVAL 必须大于 0（至少 1ms）"),
        ("YUDAO_PUSH_RECHECK_INTERVAL", "1x", "YUDAO_PUSH_RECHECK_INTERVAL 不是有效的时长（如 25s、500ms 或毫秒整数）"),
        (
            "YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL",
            "-1s",
            "YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL 必须大于 0（至少 1ms）",
        ),
    ],
)
def test_config_rejects_bad_intervals(name: str, value: str, message: str) -> None:
    with pytest.raises(ConfigError) as error:
        load_config({**BASE_ENV, name: value})
    assert str(error.value) == message
