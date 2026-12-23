"""集群调度在本轮 Redis 上认领、续租与释放。"""

import asyncio
import dataclasses
import secrets
from unittest.mock import AsyncMock

import pytest

from app.framework.common.exception import ServiceException
from app.framework.job.cluster import SYNC_KEY, JobCluster, Lease
from app.framework.tasks import PostCommitTasks
from app.infra.enums import JOB_HANDLER_EXISTS, JOB_STATUS_NORMAL, JOB_STATUS_STOP
from app.infra.job.schemas import JobSaveReqVO
from app.infra.job.service import JobService
from tests.framework.job.test_scheduler import NEVER, FuncHandler, definition, make, now_ms, ok, unchanged

from .conftest import Env

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]


async def test_claim_and_owner(env: Env) -> None:
    redis = env.resources.redis
    cluster = JobCluster(redis, AsyncMock(), AsyncMock())
    job = definition(handler=secrets.token_hex(10))
    a, b = Lease(cluster, job), Lease(cluster, job)
    now = (await redis.time())[0] * 1000
    try:
        status, wait = await a.claim(now + 60000)
        assert status == "early" and 50000 < wait <= 60000
        assert await redis.exists(a.lock, a.last) == 0  # 未到点的认领不留痕迹
        assert await a.claim(now - 1000) == ("ok", 0)
        assert 0 < await redis.pttl(a.lock) <= 30000
        assert await b.claim(now) == ("busy", 0)
        assert await redis.get(a.last) == str(now // 1000 - 1)  # 忙时不记下，之后仍可认领
        assert not await b.owner("release")
        assert not await b.renew()
        assert await a.renew()
        assert await a.owner("release")
        assert await b.claim(now) == ("ok", 0)
        assert await b.owner("release")
        assert await a.claim(now) == ("duplicate", 0)
        assert await a.claim(None) == ("ok", 0)
        assert await redis.get(a.last) == str(now // 1000)
        assert 0 < await redis.ttl(a.last) <= 86400
    finally:
        await redis.delete(a.lock, a.last)


async def test_missed_claim_offsets(env: Env) -> None:
    """错过的计划照常认领：60 秒内从计划时刻接着算，超过时从当前时刻算；更早的计划随之视为已执行。"""
    redis = env.resources.redis
    lease = Lease(JobCluster(redis, AsyncMock(), AsyncMock()), definition(handler=secrets.token_hex(10)))
    now = (await redis.time())[0] * 1000
    try:
        assert await lease.claim(now - 30_000) == ("ok", 0)
        assert await redis.get(lease.last) == str(now // 1000 - 30)
        await redis.delete(lease.lock, lease.last)
        status, offset = await lease.claim(now - 90_000)
        assert status == "ok" and 90_000 <= offset < 120_000
        assert await redis.get(lease.last) == str((now - 90_000 + offset) // 1000)
        assert await redis.eval("return redis.call('TTL', KEYS[1])", 1, lease.last) > 0
        other = Lease(lease.cluster, definition(handler=lease.lock[5:-6]))
        assert (other.lock, other.last) == (lease.lock, lease.last)
        assert await other.claim(now - 80_000) == ("duplicate", offset - 10_000)
    finally:
        await redis.delete(lease.lock, lease.last)


@pytest.mark.parametrize(("manual", "lost"), [(False, 1), (True, 1), (False, 3), (True, 3)])
async def test_lost_claim_reply(env: Env, monkeypatch: pytest.MonkeyPatch, manual: bool, lost: int) -> None:
    """认领已在 Redis 执行、应答丢失：用同一令牌重试时仍算取得，恰好执行一次；手动触发三次没有应答时放弃并
    释放锁。"""
    redis = env.resources.redis
    job = definition(handler=secrets.token_hex(10))
    cluster = JobCluster(redis, unchanged, AsyncMock())
    lease, handler = Lease(cluster, job), FuncHandler(job.handler_name, ok)
    scheduler, logs = make([handler])
    planned = (await redis.time())[0] * 1000
    evaluate, claims = redis.eval, 0

    async def lose_reply(script: str, keys: int, *args: str) -> object:
        nonlocal claims
        reply = await evaluate(script, keys, *args)
        claims += keys == 3
        if keys == 3 and claims <= lost:
            raise ConnectionError
        return reply

    monkeypatch.setattr("app.framework.job.scheduler.CLAIM_RETRY_SECONDS", 0.01)
    monkeypatch.setattr(redis, "eval", lose_reply)
    try:
        await scheduler._run_cluster(cluster, job, None if manual else planned)
        given_up = manual and lost == 3
        assert claims == (3 if given_up else lost + 1)
        assert len(handler.calls) == (not given_up)
        assert await redis.exists(lease.lock) == 0
        assert await redis.get(lease.last) == (None if manual else str(planned // 1000))
        assert len(logs.rows) == 1  # 手动触发放弃时写一条失败日志
    finally:
        await redis.delete(lease.lock, lease.last)


async def test_claim_recognized_after_lock_expired(env: Env) -> None:
    """认领的应答丢失、恢复时锁已过期：同一次触发仍算取得，别的实例按重复处理；锁被占用时先等。"""
    redis = env.resources.redis
    cluster = JobCluster(redis, AsyncMock(), AsyncMock())
    job = definition(handler=secrets.token_hex(10))
    a, b = Lease(cluster, job), Lease(cluster, job)
    planned = (await redis.time())[0] * 1000
    try:
        assert await a.claim(planned) == ("ok", 0)
        await redis.delete(a.lock)
        assert await b.claim(planned) == ("duplicate", 0)
        assert await b.claim(None) == ("ok", 0)
        assert await a.claim(planned) == ("busy", 0)
        assert await b.owner("release")
        assert await a.claim(planned) == ("ok", 0)
        assert 0 < await redis.ttl(a.last_token) <= 86400
        assert await a.owner("release")
        assert await b.claim(planned) == ("duplicate", 0)
    finally:
        await redis.delete(a.lock, a.last, a.last_token)


async def test_fast_clock_runs_once_when_redis_reaches_plan(env: Env) -> None:
    """两个实例的时钟都比 Redis 快：等到 Redis 到点后只执行一次。"""
    redis = env.resources.redis
    job = definition(handler=secrets.token_hex(10))
    lease = Lease(JobCluster(redis, AsyncMock(), AsyncMock()), job)
    seconds, micros = await redis.time()
    planned = (seconds + 2) * 1000
    handler = FuncHandler(job.handler_name, ok)
    nodes = [make([handler]) for _ in range(2)]
    try:
        await asyncio.wait_for(
            asyncio.gather(
                *(
                    scheduler._run_cluster(JobCluster(redis, unchanged, AsyncMock()), job, planned)
                    for scheduler, _ in nodes
                )
            ),
            10,
        )
        assert sum(len(logs.rows) for _, logs in nodes) == 1
        assert len(handler.calls) == 1
        assert await redis.get(lease.last) == str(planned // 1000)
        after_seconds, after_micros = await redis.time()
        assert after_seconds * 1000 + after_micros // 1000 >= planned > seconds * 1000 + micros // 1000
    finally:
        for scheduler, _ in nodes:
            await scheduler.stop()
        await redis.delete(lease.lock, lease.last)


async def test_dense_fires_survive_long_busy_lock(env: Env) -> None:
    """每秒触发、执行锁被占 7 秒：两个实例等到锁后逐个补上，每个计划时刻恰好执行一次，不受认领时钟窗口（5 秒）限制。"""
    redis = env.resources.redis
    job = definition(handler=secrets.token_hex(10), cron="* * * * * ?")
    lease = Lease(JobCluster(redis, AsyncMock(), AsyncMock()), job)
    handler = FuncHandler(job.handler_name, ok)
    nodes = [make([handler]) for _ in range(2)]
    first = (await redis.time())[0] + 1
    await redis.set(lease.lock, "other", px=8000)
    try:
        for scheduler, _ in nodes:
            scheduler.cluster = JobCluster(redis, unchanged, AsyncMock())
            assert scheduler.schedule_first(job, first * 1000)
        async with asyncio.timeout(40):
            while True:
                await asyncio.sleep(0.05)
                if int(await redis.get(lease.last) or 0) >= first + 10:
                    break
            for scheduler, _ in nodes:
                scheduler.unschedule(job.id)
            while True:
                await asyncio.sleep(0.5)
                if not await redis.exists(lease.lock):
                    break
        assert len(handler.calls) == int(await redis.get(lease.last)) - first + 1
    finally:
        for scheduler, _ in nodes:
            await scheduler.stop()
        await redis.delete(lease.lock, lease.last)


async def test_sync_replans_paused_job_on_every_instance(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """任务暂停期间错过一次触发，其中一个实例点「同步」：恢复后两个实例都不再补同步之前错过的，下一次照常。"""
    redis = env.resources.redis
    job = definition(handler=secrets.token_hex(10))
    handler = FuncHandler(job.handler_name, ok)
    row = {**dataclasses.asdict(job), "status": JOB_STATUS_STOP}
    monkeypatch.setattr("app.infra.job.service.repository.select_all", AsyncMock(return_value=[row]))
    nodes = []
    for _ in range(2):
        scheduler, _logs = make([handler])
        service = JobService(env.db, scheduler, PostCommitTasks())
        scheduler.cluster = JobCluster(redis, unchanged, service.refresh)
        assert scheduler.schedule_first(job, now_ms() + 300)
        scheduler.unschedule(job.id)
        nodes.append((scheduler, service))
    try:
        await asyncio.sleep(1)
        await nodes[0][1].sync_job()
        assert await redis.ttl(SYNC_KEY) == -1
        row["status"] = JOB_STATUS_NORMAL
        for _, service in nodes:
            await service.refresh()
        await asyncio.sleep(0.5)
        assert handler.calls == [] and all(scheduler.scheduled_ids() == [job.id] for scheduler, _ in nodes)
    finally:
        for scheduler, _ in nodes:
            await scheduler.stop()


async def test_lost_lock_stops_retry(env: Env) -> None:
    redis = env.resources.redis
    cluster = JobCluster(redis, unchanged, AsyncMock())
    job = definition(handler=secrets.token_hex(10), retry_count=2)
    lease = Lease(cluster, job)

    async def lose_lock(_: str | None) -> str:
        await redis.set(lease.lock, "other", ex=30)
        raise ValueError("失败")

    scheduler, logs = make([FuncHandler(job.handler_name, lose_lock)])
    try:
        await scheduler._run_cluster(cluster, job, (await redis.time())[0] * 1000)
        assert [row.status for row in logs.rows] == [2]
        assert await redis.get(lease.lock) == "other"
    finally:
        await scheduler.stop()
        await redis.delete(lease.lock, lease.last)


async def test_manual_waits_and_rechecks(env: Env) -> None:
    redis = env.resources.redis
    current = AsyncMock(return_value=None)
    cluster = JobCluster(redis, current, AsyncMock())
    job = definition(handler=secrets.token_hex(10))
    lease = Lease(cluster, job)
    scheduler, logs = make([FuncHandler(job.handler_name, ok)])
    scheduler.cluster = cluster
    try:
        assert await lease.claim(None) == ("ok", 0)
        scheduler.trigger(job)
        await asyncio.sleep(0.3)
        current.assert_not_awaited()
        assert await lease.owner("release")
        await asyncio.wait_for(cluster.wake.wait(), 3)
        current.assert_awaited_once_with(job, None)
        assert not logs.rows
        assert await redis.get(lease.last) is None
    finally:
        await scheduler.stop()
        await redis.delete(lease.lock)


async def test_lease_loss_cancels_handler_and_records_failure(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    redis = env.resources.redis
    cluster = JobCluster(redis, unchanged, AsyncMock())
    job = definition(handler=secrets.token_hex(10), retry_count=1)
    lease = Lease(cluster, job)
    monkeypatch.setattr("app.framework.job.cluster.LEASE_MS", 1500)

    async def slow(_: str | None) -> str:
        await redis.set(lease.lock, "other", ex=30)
        await asyncio.sleep(60)
        return "未取消"

    scheduler, logs = make([FuncHandler(job.handler_name, slow)])
    try:
        await asyncio.wait_for(scheduler._run_cluster(cluster, job, (await redis.time())[0] * 1000), 4)
        assert [row.status for row in logs.rows] == [2]
        assert logs.rows[0].result.startswith("RuntimeError: ")
        assert await redis.get(lease.lock) == "other"
    finally:
        await scheduler.stop()
        await redis.delete(lease.lock, lease.last)


def job_node(env: Env, *handlers: str) -> JobService:
    """一个实例：进程内的锁与调度器各自独立，只共用数据库。"""
    scheduler, _ = make([FuncHandler(name, ok) for name in handlers])
    return JobService(env.db, scheduler, PostCommitTasks())


def save_req(handler: str, job_id: int | None = None) -> JobSaveReqVO:
    return JobSaveReqVO(
        id=job_id, name=handler, handler_name=handler, cron_expression=NEVER, retry_count=0, retry_interval=0
    )


async def test_instances_create_same_handler_once(env: Env) -> None:
    handler = "it" + secrets.token_hex(8)
    nodes = [job_node(env, handler) for _ in range(4)]
    try:
        results = await asyncio.gather(
            *(node.create_job(1, save_req(handler)) for node in nodes), return_exceptions=True
        )
        created = [result for result in results if isinstance(result, int)]
        refused = [result for result in results if isinstance(result, ServiceException)]
        assert len(created) == 1, results
        assert [error.code for error in refused] == [JOB_HANDLER_EXISTS.code] * 3, results
        rows = await env.sql("SELECT id FROM infra_job WHERE handler_name = :name", name=handler)
        assert [row[0] for row in rows] == created
    finally:
        for node in nodes:
            await node._scheduler.stop()
        await env.sql("DELETE FROM infra_job WHERE handler_name = :name", name=handler)


async def test_instances_rename_and_create_same_handler(env: Env) -> None:
    """一个实例把任务改成某处理器，另一个实例同时用它创建：只有一个成功。"""
    old, new = "it" + secrets.token_hex(8), "it" + secrets.token_hex(8)
    a, b = job_node(env, old, new), job_node(env, old, new)
    try:
        job_id = await a.create_job(1, save_req(old))
        results = await asyncio.gather(
            a.update_job(1, save_req(new, job_id)), b.create_job(1, save_req(new)), return_exceptions=True
        )
        refused = [result for result in results if isinstance(result, ServiceException)]
        assert [error.code for error in refused] == [JOB_HANDLER_EXISTS.code], results
        rows = await env.sql("SELECT id FROM infra_job WHERE handler_name = :name", name=new)
        assert len(rows) == 1
    finally:
        for node in (a, b):
            await node._scheduler.stop()
        await env.sql("DELETE FROM infra_job WHERE handler_name IN (:old, :new)", old=old, new=new)
