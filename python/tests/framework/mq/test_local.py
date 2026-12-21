"""进程内总线：按类型路由、多消费者、异常隔离、上下文透传与停机等待。"""

from __future__ import annotations

import asyncio
import contextvars
import logging
from dataclasses import dataclass

import pytest

from app.framework.mq import LocalBus

_tenant: contextvars.ContextVar[int | None] = contextvars.ContextVar("tenant", default=None)


@dataclass(frozen=True)
class _Sent:
    mobile: str


@dataclass(frozen=True)
class _SubSent(_Sent):
    pass


async def test_publish_routes_by_exact_type_to_every_consumer() -> None:
    bus = LocalBus()
    got: list[tuple[str, str, int | None]] = []

    async def first(message: _Sent) -> None:
        got.append(("first", message.mobile, _tenant.get()))

    async def second(message: _Sent) -> None:
        got.append(("second", message.mobile, _tenant.get()))

    bus.subscribe(_Sent, first)
    bus.subscribe(_Sent, second)
    _tenant.set(7)
    assert bus.publish(_Sent("138")) == 2
    assert bus.publish(_SubSent("139")) == 0
    assert bus.publish("other") == 0
    assert await bus.wait(1)
    assert sorted(got) == [("first", "138", 7), ("second", "138", 7)]


async def test_consumer_error_is_isolated_and_logs_no_payload(caplog: pytest.LogCaptureFixture) -> None:
    bus = LocalBus()
    got: list[str] = []

    async def broken(message: _Sent) -> None:
        raise ValueError("secret " + message.mobile)

    async def healthy(message: _Sent) -> None:
        got.append(message.mobile)

    bus.subscribe(_Sent, broken)
    bus.subscribe(_Sent, healthy)
    with caplog.at_level(logging.ERROR, logger="app.framework.mq.local"):
        assert bus.publish(_Sent("13800000000")) == 2
        assert await bus.wait(1)
    assert got == ["13800000000"]
    assert "ValueError" in caplog.text
    assert "_Sent" in caplog.text
    assert "13800000000" not in caplog.text


async def test_wait_times_out_then_can_publish_again() -> None:
    bus = LocalBus()
    release = asyncio.Event()

    async def slow(_message: _Sent) -> None:
        await release.wait()

    bus.subscribe(_Sent, slow)
    assert await bus.wait(0.01)
    bus.publish(_Sent("1"))
    assert not await bus.wait(0.05)
    release.set()
    assert await bus.wait(1)
    bus.publish(_Sent("2"))
    assert await bus.wait(1)
