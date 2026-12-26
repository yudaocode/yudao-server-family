"""短信验证码签发的数据库命名锁与提交后的发送（真库：本轮专用 MySQL 或 PostgreSQL，与 Redis）。

复核问题：旧实现用 10 秒的 Redis 锁，查最新记录与插入跨越租期时两次签发都可能通过。现在锁与查询、插入在同一 READ
COMMITTED 事务与连接上（`Database.locked_transaction`）。短信服务换成本地记录器，只记录发送调度：

- 持锁事务停在「已读最新记录、尚未插入」处超过旧租期（11 秒）：并发的同一手机号按发送过快拒绝，其它手机号不受影响；
  放行后只有一条记录、只发送一次，之后另一场景的当日序号为 2；
- 提交前：持锁中途出错、被取消时事务回滚、锁随之释放、不发送，下一次签发照常成功；
- 确认提交后请求被取消（两种库的发送准备阶段；MySQL 另有释放命名锁时）：验证码保留，发送照常调度且只调度一次，重试按
  发送间隔拒绝、不重复发送；
- MySQL 的命名锁按实例共享：锁名带库名，同一实例上另一个库的同一手机号立即拿到锁，本库仍互斥；
- PostgreSQL 的咨询锁沿用 b90cf6d 的名称：模拟旧版本持有同一手机号的咨询锁时，新版本按发送过快拒绝。
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import time
from typing import Any

import pytest
from sqlalchemy import text

from app.framework.common.exception import ServiceException
from app.framework.db import MYSQL_LOCK_NAME_SQL, POSTGRESQL, Database, LockRow, NamedLockBusyError
from app.framework.db.database import _lock_row, _try_transaction_lock
from app.framework.tenant import TenantScope
from app.system.enums import SMS_CODE_SEND_TOO_FAST
from app.system.sms import repository
from app.system.sms.code import SEND_ADVISORY_LOCK_NAME, SEND_LOCK_NAMESPACE, SmsCodeConfig, SmsCodeService

from .conftest import Env

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

# 旧实现 Redis 锁的租期是 10 秒，持锁事务停得比它久
OLD_LEASE_SECONDS = 10
SCENE_LOGIN, SCENE_RESET = 21, 23


class RecordingSms:
    """短信服务的本地记录器：记录验证码签发之后的发送调度。传入 gate 时发送停在 gate 处（模拟查模板、渠道与写发送日志
    的等待），放行后才记下这次发送。"""

    def __init__(self, gate: asyncio.Event | None = None) -> None:
        self.sent: list[str] = []
        self.entered = asyncio.Event()
        self._gate = gate

    async def send_single_sms(self, operator: int | None, **kwargs: Any) -> int:
        self.entered.set()
        if self._gate is not None:
            await self._gate.wait()
        self.sent.append(kwargs["mobile"])
        return 0


def new_mobile() -> str:
    return "139" + "".join(secrets.choice("0123456789") for _ in range(8))


def new_ip() -> str:
    # IP 额度在 Redis 里按 IP 计数，每次签发用新的 IP，互不影响
    return "10.{}.{}.{}".format(*(secrets.randbelow(250) + 1 for _ in range(3)))


def is_mysql(env: Env) -> bool:
    return env.db.kind == "mysql"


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
    """没有连接持有该手机号的签发锁：MySQL 的 IS_USED_LOCK 为 NULL；其它库由另一个事务立即拿到同名锁（事务结束
    即释放）。作废的连接由服务端稍后释放，最多等 3 秒。"""
    for _ in range(30):
        if is_mysql(env):
            rows = await env.sql(
                f"SELECT IS_USED_LOCK({MYSQL_LOCK_NAME_SQL})", namespace=SEND_LOCK_NAMESPACE, key=mobile
            )
            free = rows[0][0] is None
        else:
            async with env.db.engine.begin() as conn:
                free = await _try_transaction_lock(conn, env.db.kind, SEND_ADVISORY_LOCK_NAME.format(mobile))
        if free:
            return True
        await asyncio.sleep(0.1)
    return False


def service(env: Env, sms: RecordingSms) -> SmsCodeService:
    return SmsCodeService(
        env.db,
        env.resources.redis,
        sms,  # type: ignore[arg-type]
        SmsCodeConfig(),
        env.app.state.post_commit,
    )


async def drain(env: Env) -> None:
    """等提交后的任务（发送调度）结束。"""
    await env.app.state.post_commit.drain(10)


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
    await drain(env)
    assert await codes(env, mobile) == []
    assert sms.sent == []
    assert await lock_free(env, mobile)

    monkeypatch.undo()
    await codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip())
    assert await codes(env, mobile) == [(SCENE_LOGIN, 1)]
    assert sms.sent == [mobile]


async def test_cancelled_before_commit_rolls_back_without_sending(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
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
    await drain(env)
    assert await lock_free(env, mobile)
    assert await codes(env, mobile) == []
    assert sms.sent == []

    monkeypatch.undo()
    await codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip())
    assert await codes(env, mobile) == [(SCENE_LOGIN, 1)]
    assert sms.sent == [mobile]


async def test_cancelled_during_send_preparation_sends_once(env: Env) -> None:
    scope = TenantScope.of(await env.create_tenant())
    gate = asyncio.Event()
    sms = RecordingSms(gate)
    codes_service = service(env, sms)
    mobile = new_mobile()

    request = asyncio.create_task(codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip()))
    await asyncio.wait_for(sms.entered.wait(), timeout=30)
    # 签发已提交，发送停在准备阶段（查模板、渠道与写发送日志）时请求被取消
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    assert await codes(env, mobile) == [(SCENE_LOGIN, 1)]
    assert sms.sent == []
    assert env.app.state.post_commit.pending_count >= 1

    gate.set()
    await drain(env)
    assert sms.sent == [mobile]
    assert await lock_free(env, mobile)
    # 已签发的验证码照常占用发送间隔：马上重试按发送过快拒绝，不会重复发送
    with pytest.raises(ServiceException) as raised:
        await codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip())
    assert raised.value.code == SMS_CODE_SEND_TOO_FAST.code
    await drain(env)
    assert sms.sent == [mobile]
    assert await codes(env, mobile) == [(SCENE_LOGIN, 1)]


async def test_mysql_cancelled_while_releasing_lock_sends_once(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    if not is_mysql(env):
        pytest.skip("MySQL 在提交之后才释放命名锁（PostgreSQL 的咨询锁随事务释放）")
    scope = TenantScope.of(await env.create_tenant())
    sms = RecordingSms()
    codes_service = service(env, sms)
    mobile = new_mobile()
    entered, gate = asyncio.Event(), asyncio.Event()
    original = Database._release_mysql_lock

    async def paused_release(conn: Any, lock: Any) -> None:
        # 业务事务已提交、尚未释放命名锁：请求在这里被取消，之后照常释放（原实现的作废连接分支同样释放）
        entered.set()
        try:
            await gate.wait()
        finally:
            await original(conn, lock)

    monkeypatch.setattr(Database, "_release_mysql_lock", staticmethod(paused_release))
    request = asyncio.create_task(codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip()))
    await asyncio.wait_for(entered.wait(), timeout=30)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    await drain(env)
    assert await codes(env, mobile) == [(SCENE_LOGIN, 1)]
    assert sms.sent == [mobile]
    assert await lock_free(env, mobile)


async def test_mysql_lock_name_scoped_to_database(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    if not is_mysql(env):
        pytest.skip("MySQL 的命名锁按实例共享（PostgreSQL 的咨询锁本身按库区分）")
    scope = TenantScope.of(await env.create_tenant())
    sms = RecordingSms()
    codes_service = service(env, sms)
    mobile = new_mobile()
    paused = PausedInsert(monkeypatch, mobile)
    holder = asyncio.create_task(codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip()))
    await asyncio.wait_for(paused.entered.wait(), timeout=30)

    lock = {"namespace": SEND_LOCK_NAMESPACE, "key": mobile}
    legacy = {"n": "sms_code_send_lock:" + mobile}  # 对照：b90cf6d 的原样短名（不带库名）
    async with env.db.engine.connect() as mine, env.db.engine.connect() as peer:
        try:
            # 服务端拼出的锁名同 115d495 与 PHP、Node.js：yudao:sms_code_send:SHA-1(库名:手机号)
            database = (await mine.execute(text("SELECT DATABASE()"))).scalar_one()
            expected = "yudao:sms_code_send:" + hashlib.sha1(f"{database}:{mobile}".encode()).hexdigest()
            assert (await mine.execute(text(f"SELECT {MYSQL_LOCK_NAME_SQL}"), lock)).scalar_one() == expected
            # 同一实例上的另一个库（information_schema 人人可用）：同一手机号的锁名不同，立即拿到
            await peer.exec_driver_sql("USE information_schema")
            assert (await peer.execute(text(f"SELECT GET_LOCK({MYSQL_LOCK_NAME_SQL}, 0)"), lock)).scalar_one() == 1
            # 本库：仍被签发事务持有
            assert (await mine.execute(text(f"SELECT GET_LOCK({MYSQL_LOCK_NAME_SQL}, 0)"), lock)).scalar_one() == 0
            # 对照：不带库名的旧锁名在两个库之间互相占用（误判发送过快）
            assert (await mine.execute(text("SELECT GET_LOCK(:n, 0)"), legacy)).scalar_one() == 1
            assert (await peer.execute(text("SELECT GET_LOCK(:n, 0)"), legacy)).scalar_one() == 0
        finally:
            await mine.execute(text("SELECT RELEASE_ALL_LOCKS()"))
            await mine.rollback()
            await peer.invalidate()  # 改过当前库的连接不还回连接池

    paused.gate.set()
    await asyncio.wait_for(holder, timeout=30)
    await drain(env)
    assert await codes(env, mobile) == [(SCENE_LOGIN, 1)]
    assert sms.sent == [mobile]
    assert await lock_free(env, mobile)


async def test_oceanbase_row_lock_serializes_first_sends(env: Env) -> None:
    """OceanBase 用占位行代替命名锁：从未用过的手机号并发首发只成功一次，不留占位行。"""
    if not is_mysql(env) or "OceanBase" not in (await env.sql("SELECT VERSION()"))[0][0]:
        pytest.skip("只有 OceanBase 用占位行")
    scope = TenantScope.of(await env.create_tenant())
    sms = RecordingSms()
    codes_service = service(env, sms)
    for _ in range(10):
        mobile = new_mobile()
        results = await asyncio.gather(
            *(codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip()) for _ in range(6)),
            return_exceptions=True,
        )
        failed = [error for error in results if error is not None]
        assert [getattr(error, "code", error) for error in failed] == [SMS_CODE_SEND_TOO_FAST.code] * 5
        assert await codes(env, mobile) == [(SCENE_LOGIN, 1)] and sms.sent.count(mobile) == 1
    assert (await env.sql("SELECT COUNT(*) FROM system_sms_code WHERE id < 0"))[0][0] == 0


async def test_oceanbase_row_lock_wait_times_out_as_busy(env: Env) -> None:
    """占位行被占着时，另一个事务等到数据库的等锁时限后按锁忙返回，不当作系统异常；持有者提交后马上能取得。"""
    if not is_mysql(env) or "OceanBase" not in (await env.sql("SELECT VERSION()"))[0][0]:
        pytest.skip("只有 OceanBase 用占位行")
    row = LockRow("infra_job", ("name", "status", "handler_name", "cron_expression"))
    name = "it:" + secrets.token_hex(8)
    async with env.db.engine.connect() as holder, env.db.engine.connect() as waiter:
        for conn in (holder, waiter):
            await conn.execution_options(isolation_level="READ COMMITTED")
        try:
            await waiter.exec_driver_sql("SET SESSION ob_query_timeout = 3000000")  # 微秒；夹具全局设为 90 秒
            await _lock_row(holder, row, name)
            began = time.monotonic()
            with pytest.raises(NamedLockBusyError):
                await _lock_row(waiter, row, name)
            assert 2 < time.monotonic() - began < 30  # 确实等到了时限
            await waiter.rollback()
            await holder.commit()
            await _lock_row(waiter, row, name)
            await waiter.commit()
        finally:
            await waiter.invalidate()  # 改过会话变量的连接不还回连接池


async def test_postgres_advisory_lock_shared_with_previous_version(env: Env) -> None:
    """b90cf6d 的 PostgreSQL 签发锁是 `pg_try_advisory_xact_lock(SHA-256("sms_code_send_lock:手机号") 前 8 字节)`：另一
    个事务按旧版本的写法持有该锁时，新版本同一手机号按发送过快拒绝、不写验证码；旧事务结束后照常签发。"""
    if env.db.kind != POSTGRESQL:
        pytest.skip("旧版本只有 PostgreSQL 用这个咨询锁（MySQL 混版切换按排空旧版签发处理，python/AGENTS.md 第 13 节）")
    scope = TenantScope.of(await env.create_tenant())
    sms = RecordingSms()
    codes_service = service(env, sms)
    mobile = new_mobile()
    # 按 b90cf6d 的公式独立计算（不经当前实现，固定向量见 test_db_dialect.py）
    digest = hashlib.sha256(("sms_code_send_lock:" + mobile).encode()).digest()
    legacy_key = int.from_bytes(digest[:8], "big", signed=True)
    async with env.db.engine.connect() as old_version, old_version.begin():
        held = await old_version.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": legacy_key})
        assert held.scalar_one() is True
        with pytest.raises(ServiceException) as caught:
            await codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip())
        assert caught.value.code == SMS_CODE_SEND_TOO_FAST.code
        assert await codes(env, mobile) == []
    await codes_service.send_sms_code(scope, None, mobile, SCENE_LOGIN, new_ip())
    await drain(env)
    assert await codes(env, mobile) == [(SCENE_LOGIN, 1)]
    assert sms.sent == [mobile]
