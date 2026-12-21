"""限流、幂等的 Key 解析与检查流程（存储用内存替身）。

Redis 脚本与 SET NX 见 tests/integration/test_protection_redis.py。
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum
from io import BytesIO

import pytest
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from starlette.datastructures import UploadFile

from app.framework.common.exception import ServiceException
from app.framework.protection import (
    IdempotentGuard,
    IdempotentOptions,
    KeyContext,
    RateLimiter,
    RateLimiterOptions,
    join_args,
    md5,
)
from app.framework.protection import idempotent as idem
from app.framework.protection import ratelimiter as rl


class _Req(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    mobile: str
    user_id: int | None = None


@dataclass
class _Point:
    x: int
    y: float


class _Color(Enum):
    RED = 1


def test_md5_matches_hutool() -> None:
    assert md5("中文") == hashlib.md5("中文".encode()).hexdigest()
    assert md5("") == "d41d8cd98f00b204e9800998ecf8427e"


def test_join_args_follows_java_to_string() -> None:
    upload = UploadFile(BytesIO(b"x"), filename="a.txt")
    args: list[object] = [
        None,
        True,
        12,
        1.0,
        "s",
        [1, None],
        {"b": 2, "a": None},
        _Req(mobile="138", user_id=None),
        _Point(1, 2.5),
        _Color.RED,
        upload,
    ]
    assert join_args(args) == (
        ",true,12,1.0,s,[1, null],{a=null, b=2},_Req(mobile=138, userId=null),_Point(x=1, y=2.5),RED,"
    )
    assert join_args([]) == ""


def test_key_context_parts() -> None:
    anonymous = KeyContext("m")
    assert anonymous.user_part() == "nullnull"
    assert anonymous.client_ip_part() == "null"
    user = KeyContext("m", (), login_user_id=1, login_user_type=2, client_ip="10.0.0.1")
    assert user.user_part() == "12"
    assert user.client_ip_part() == "10.0.0.1"
    assert KeyContext.from_request(None, "m", 1) == KeyContext("m", (1,))


def test_key_resolvers() -> None:
    key = KeyContext("a.B.c", ("x", 1), login_user_id=7, login_user_type=2, client_ip="1.2.3.4")
    options = RateLimiterOptions(key_arg="mobile")
    assert rl.default_key_resolver(key, options) == md5("a.B.cx,1")
    assert rl.user_key_resolver(key, options) == md5("a.B.cx,172")
    assert rl.client_ip_key_resolver(key, options) == md5("a.B.cx,11.2.3.4")
    assert rl.server_node_key_resolver("h@9")(key, options) == md5("a.B.cx,1h@9")
    assert rl.expression_key_resolver(lambda args, arg: f"{arg}:{args[0]}")(key, options) == "mobile:x"
    idem_options = IdempotentOptions(key_arg="k")
    assert idem.default_key_resolver(key, idem_options) == md5("a.B.cx,1")
    assert idem.user_key_resolver(key, idem_options) == md5("a.B.cx,172")
    assert idem.expression_key_resolver(lambda _args, arg: arg)(key, idem_options) == "k"


class _FakeLimiterStore:
    def __init__(self, allow: bool) -> None:
        self.allow = allow
        self.calls: list[tuple[str, int, int]] = []

    async def try_acquire(self, key: str, count: int, interval_seconds: int) -> bool:
        self.calls.append((key, count, interval_seconds))
        return self.allow


async def test_rate_limiter_defaults_and_reject_message() -> None:
    store = _FakeLimiterStore(allow=True)
    key = KeyContext("m", ("a",))
    await RateLimiter(store).check(RateLimiterOptions(), key)
    assert store.calls == [(md5("ma"), 100, 1)]

    store.allow = False
    with pytest.raises(ServiceException) as blank:
        await RateLimiter(store).check(RateLimiterOptions(message="  "), key)
    assert (blank.value.code, blank.value.msg) == (429, "请求过于频繁，请稍后重试")
    with pytest.raises(ServiceException) as custom:
        await RateLimiter(store).check(RateLimiterOptions(window=timedelta(milliseconds=2500), message="慢点"), key)
    assert (custom.value.code, custom.value.msg) == (429, "慢点")
    # 窗口按整秒计，舍去不足 1 秒的部分
    assert store.calls[-1][2] == 2


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (RateLimiterOptions(window=timedelta(milliseconds=999)), "限流窗口必须至少 1 秒"),
        (RateLimiterOptions(count=0), "限流次数必须至少 1"),
    ],
)
async def test_rate_limiter_invalid_options(options: RateLimiterOptions, message: str) -> None:
    store = _FakeLimiterStore(allow=True)
    with pytest.raises(ValueError, match=message):
        await RateLimiter(store).check(options, KeyContext("m"))
    assert store.calls == []


class _FakeIdempotentStore:
    def __init__(self) -> None:
        self.keys: dict[str, int] = {}
        self.deleted: list[str] = []
        self.fail_delete = False

    async def set_if_absent(self, key: str, timeout_millis: int) -> bool:
        if key in self.keys:
            return False
        self.keys[key] = timeout_millis
        return True

    async def delete(self, key: str) -> None:
        self.deleted.append(key)
        if self.fail_delete:
            raise ConnectionError("redis down")
        self.keys.pop(key, None)


async def test_idempotent_success_keeps_key_and_rejects_repeat() -> None:
    store = _FakeIdempotentStore()
    guard = IdempotentGuard(store)
    key = KeyContext("m", (1,))

    async def body() -> int:
        return 42

    assert await guard.run(IdempotentOptions(), key, body) == 42
    assert store.keys == {md5("m1"): 1000}
    with pytest.raises(ServiceException) as repeated:
        await guard.run(IdempotentOptions(), key, body)
    assert (repeated.value.code, repeated.value.msg) == (900, "重复请求，请稍后重试")
    with pytest.raises(ServiceException) as empty:
        await guard.run(IdempotentOptions(message=""), key, body)
    assert empty.value.msg == ""


async def test_idempotent_exception_deletes_key_unless_kept() -> None:
    store = _FakeIdempotentStore()
    guard = IdempotentGuard(store)

    async def fail() -> int:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await guard.run(IdempotentOptions(), KeyContext("a"), fail)
    assert md5("a") not in store.keys
    with pytest.raises(RuntimeError, match="boom"):
        await guard.run(IdempotentOptions(delete_key_when_exception=False), KeyContext("b"), fail)
    assert md5("b") in store.keys
    # 删除失败只记日志，仍抛业务异常
    store.fail_delete = True
    with pytest.raises(RuntimeError, match="boom"):
        await guard.run(IdempotentOptions(), KeyContext("c"), fail)
    assert store.deleted[-1] == md5("c")


async def test_idempotent_cancel_deletes_key() -> None:
    store = _FakeIdempotentStore()
    guard = IdempotentGuard(store)
    started = asyncio.Event()

    async def slow() -> None:
        started.set()
        await asyncio.sleep(10)

    task = asyncio.create_task(guard.run(IdempotentOptions(), KeyContext("s"), slow))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert md5("s") not in store.keys


async def test_idempotent_invalid_timeout() -> None:
    store = _FakeIdempotentStore()

    async def body() -> None:
        return None

    with pytest.raises(ValueError, match="幂等超时时间必须至少 1 毫秒"):
        await IdempotentGuard(store).run(IdempotentOptions(timeout=timedelta(microseconds=999)), KeyContext("m"), body)
    assert store.keys == {}
