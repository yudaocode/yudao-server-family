"""集群调度在本轮 Redis 上认领、续租与释放。"""

import asyncio
import secrets
from unittest.mock import AsyncMock

import pytest

from app.framework.job.cluster import JobCluster, Lease
from tests.framework.job.test_scheduler import FuncHandler, definition, make, ok

from .conftest import Env

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]


async def test_claim_and_owner(env: Env) -> None:
    redis = env.resources.redis
    cluster = JobCluster(redis, AsyncMock(), AsyncMock())
    job = definition(handler=secrets.token_hex(10))
    a, b = Lease(cluster, job), Lease(cluster, job)
    now = (await redis.time())[0] * 1000
    try:
        assert await a.claim(now - 6000) == "outside"
        assert await a.claim(now + 60000) == "outside"
        assert await a.claim(now - 1000) == "ok"
        assert await b.claim(now) == "busy"
        assert not await b.owner("release")
        assert not await b.renew()
        assert await a.renew()
        assert await a.owner("release")
        assert await a.claim(now) == "duplicate"
        assert await a.claim(None) == "ok"
        assert await redis.get(a.last) == str(now // 1000)
    finally:
        await redis.delete(a.lock, a.last)


async def test_lost_lock_stops_retry(env: Env) -> None:
    redis = env.resources.redis
    cluster = JobCluster(redis, AsyncMock(return_value=True), AsyncMock())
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
    current = AsyncMock(return_value=False)
    cluster = JobCluster(redis, current, AsyncMock())
    job = definition(handler=secrets.token_hex(10))
    lease = Lease(cluster, job)
    scheduler, logs = make([FuncHandler(job.handler_name, ok)])
    scheduler.cluster = cluster
    try:
        assert await lease.claim(None) == "ok"
        scheduler.trigger(job)
        await asyncio.sleep(0.3)
        current.assert_not_awaited()
        assert await lease.owner("release")
        await asyncio.wait_for(cluster.wake.wait(), 3)
        current.assert_awaited_once_with(job, True)
        assert not logs.rows
        assert await redis.get(lease.last) is None
    finally:
        await scheduler.stop()
        await redis.delete(lease.lock)


async def test_lease_loss_cancels_handler_and_records_failure(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    redis = env.resources.redis
    cluster = JobCluster(redis, AsyncMock(return_value=True), AsyncMock())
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
