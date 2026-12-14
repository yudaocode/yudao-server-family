"""短信验证码签发的数据库命名锁（真库，本轮专用 MySQL 与 Redis）。

复核问题：旧实现用 10 秒的 Redis 锁，查最新记录与插入跨越租期时两次签发都可能通过。现在锁与查询、插入在同一事务与连接
上（`Database.locked_transaction`）。用例让持锁事务停在「已读最新记录、尚未插入」处，等过旧租期（11 秒）再并发签发：

- 并发的同一手机号按发送过快拒绝，其它手机号不受影响；放行后只有一条记录、只发送一次，之后另一场景的当日序号为 2；
- 持锁中途出错、被取消时事务回滚、锁随之释放，下一次签发照常成功。
"""

from __future__ import annotations

import asyncio
import secrets
from typing import Any

import pytest

from app.framework.exception import ServiceException
from app.framework.tenant import TenantScope
from app.system.error_code import SMS_CODE_SEND_TOO_FAST
from app.system.sms import repository
from app.system.sms.code import SEND_LOCK_NAME, SmsCodeConfig, SmsCodeService

from .conftest import Env

pytestmark = pytest.mark.integration

# 旧实现 Redis 锁的租期是 10 秒，持锁事务停得比它久
OLD_LEASE_SECONDS = 10
SCENE_LOGIN, SCENE_RESET = 21, 23


class RecordingSms:
    """只记录发送请求的短信服务替身（验证码签发之后的发送）。"""

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_single_sms(self, operator: int | None, **kwargs: Any) -> int:
        self.sent.append(kwargs["mobile"])
        return 0


def new_mobile() -> str:
    return "139" + "".join(secrets.choice("0123456789") for _ in range(8))


def new_ip() -> str:
    # IP 额度在 Redis 里按 IP 计数，每次签发用新的 IP，互不影响
    return "10.{}.{}.{}".format(*(secrets.randbelow(250) + 1 for _ in range(3)))


class PausedInsert:
    """让指定手机号的第一次验证码插入停在 gate 处（已读最新记录、已占 IP 额度、尚未写入）。

    只停第一次：锁失效时并发的签发会直接写入并让断言失败，而不是同样卡在 gate 上。
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, mobile: str, fail: bool = False) -> None:
        self.entered = asyncio.Event()
        self.gate = asyncio.Event()
        original = repository.insert_code

        async def insert_code(session: Any, values: dict[str, Any], now: Any, op: int | None) -> int:
            if values["mobile"] == mobile and not self.entered.is_set():
                self.entered.set()
                await self.gate.wait()
                if fail:
                    raise RuntimeError("模拟写入失败")
            return await original(session, values, now, op)

        monkeypatch.setattr(repository, "insert_code", insert_code)


async def codes(env: Env, mobile: str) -> list[tuple[int, int]]:
    rows = await env.sql("SELECT scene, today_index FROM system_sms_code WHERE mobile = :m ORDER BY id", m=mobile)
    return [(int(row[0]), int(row[1])) for row in rows]


async def lock_free(env: Env, mobile: str) -> bool:
    """MySQL IS_USED_LOCK 为 NULL：没有连接持有该手机号的签发锁（作废的连接由服务端稍后释放，最多等 3 秒）。"""
    for _ in range(30):
        rows = await env.sql("SELECT IS_USED_LOCK(:n)", n=SEND_LOCK_NAME.format(mobile))
        if rows[0][0] is None:
            return True
        await asyncio.sleep(0.1)
    return False


def service(env: Env, sms: RecordingSms) -> SmsCodeService:
    return SmsCodeService(env.db, env.resources.redis, sms, SmsCodeConfig())  # type: ignore[arg-type]


async def test_slow_transaction_beyond_old_lease_stays_exclusive(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    tenant = await env.create_tenant()
    scope = TenantScope.of(tenant)
    sms = RecordingSms()
    codes_service = service(env, sms)
    mobile, other = new_mobile(), new_mobile()
    paused = PausedInsert(monkeypatch, mobile)

    first = asyncio.create_task(codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip()))
    await asyncio.wait_for(paused.entered.wait(), timeout=30)
    await asyncio.sleep(OLD_LEASE_SECONDS + 1)
    assert not first.done()

    # 持锁事务已经超过旧租期：同一手机号仍按发送过快拒绝，两个场景都一样
    for scene in (SCENE_LOGIN, SCENE_RESET):
        with pytest.raises(ServiceException) as raised:
            await codes_service.send_sms_code(scope, None, mobile, scene, new_ip())
        assert raised.value.code == SMS_CODE_SEND_TOO_FAST.code
    # 锁按手机号：别的手机号照常签发
    await codes_service.send_sms_code(scope, None, other, SCENE_LOGIN, new_ip())
    assert await codes(env, other) == [(SCENE_LOGIN, 1)]

    paused.gate.set()
    await asyncio.wait_for(first, timeout=30)
    assert await codes(env, mobile) == [(SCENE_LOGIN, 1)]
    assert sms.sent.count(mobile) == 1
    assert await lock_free(env, mobile)

    # 锁已释放；登录场景仍在发送间隔内，找回密码场景照常签发，当日序号接着算
    with pytest.raises(ServiceException) as raised:
        await codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip())
    assert raised.value.code == SMS_CODE_SEND_TOO_FAST.code
    await codes_service.send_sms_code(scope, None, mobile, SCENE_RESET, new_ip())
    assert await codes(env, mobile) == [(SCENE_LOGIN, 1), (SCENE_RESET, 2)]
    assert sms.sent.count(mobile) == 2


async def test_failed_insert_rolls_back_and_releases_lock(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    scope = TenantScope.of(await env.create_tenant())
    sms = RecordingSms()
    codes_service = service(env, sms)
    mobile = new_mobile()
    paused = PausedInsert(monkeypatch, mobile, fail=True)
    paused.gate.set()

    with pytest.raises(RuntimeError, match="模拟写入失败"):
        await codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip())
    assert await codes(env, mobile) == []
    assert sms.sent == []
    assert await lock_free(env, mobile)

    monkeypatch.undo()
    await codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip())
    assert await codes(env, mobile) == [(SCENE_LOGIN, 1)]
    assert sms.sent == [mobile]


async def test_cancelled_holder_rolls_back_and_releases_lock(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    scope = TenantScope.of(await env.create_tenant())
    sms = RecordingSms()
    codes_service = service(env, sms)
    mobile = new_mobile()
    paused = PausedInsert(monkeypatch, mobile)

    holder = asyncio.create_task(codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip()))
    await asyncio.wait_for(paused.entered.wait(), timeout=30)
    holder.cancel()
    with pytest.raises(asyncio.CancelledError):
        await holder
    assert await lock_free(env, mobile)
    assert await codes(env, mobile) == []

    monkeypatch.undo()
    await codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip())
    assert await codes(env, mobile) == [(SCENE_LOGIN, 1)]
    assert sms.sent == [mobile]
