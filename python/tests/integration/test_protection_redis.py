"""限流 Redisson 兼容脚本、幂等 SET NX 在本轮专用 Redis 上的行为。只写、删 py-test-* 键。"""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis

from app.framework.protection.idempotent import RedisIdempotentStore
from app.framework.protection.idempotent import format_key as idempotent_key
from app.framework.protection.ratelimiter import RedisRateLimiterStore
from app.framework.protection.ratelimiter import format_key as limiter_key
from app.framework.redis import connect

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]


@pytest.fixture
async def redis() -> AsyncIterator[Redis]:
    url = os.environ.get("YUDAO_TEST_REDIS_URL")
    if not url:
        pytest.exit("真库集成测试需要 YUDAO_TEST_REDIS_URL（本轮专用 Redis），不回退到其它库", returncode=2)
    client = connect(url)
    try:
        yield client
    finally:
        await client.aclose()


async def test_rate_limiter_window_and_redisson_layout(redis: Redis) -> None:
    store = RedisRateLimiterStore(redis)
    key = "py-test-" + secrets.token_hex(6)
    name = limiter_key(key)
    try:
        assert [await store.try_acquire(key, 2, 1) for _ in range(3)] == [True, True, False]
        assert await redis.hgetall(name) == {"rate": "2", "interval": "1000", "type": "0"}
        assert await redis.get("{" + name + "}:value") == "0"
        assert await redis.zcard("{" + name + "}:permits") == 2
        assert 0 < await redis.pttl(name) <= 1000
        # 窗口过后许可释放
        await asyncio.sleep(1.1)
        assert await store.try_acquire(key, 2, 1)
        # 配置变化：覆盖配置并清空额度（setRate）
        assert await store.try_acquire(key, 5, 2)
        assert await redis.hgetall(name) == {"rate": "5", "interval": "2000", "type": "0"}
        assert await redis.get("{" + name + "}:value") == "4"
    finally:
        await redis.delete(name, "{" + name + "}:value", "{" + name + "}:permits")


async def test_idempotent_set_if_absent(redis: Redis) -> None:
    store = RedisIdempotentStore(redis)
    key = "py-test-" + secrets.token_hex(6)
    try:
        assert await store.set_if_absent(key, 1000)
        assert not await store.set_if_absent(key, 1000)
        assert await redis.get(idempotent_key(key)) == ""
        assert 0 < await redis.pttl(idempotent_key(key)) <= 1000
        await store.delete(key)
        assert await store.set_if_absent(key, 50)
        await asyncio.sleep(0.1)
        assert await store.set_if_absent(key, 1000)
    finally:
        await redis.delete(idempotent_key(key))
