"""授权 state 的存取（JustAuth 的 Redis 版 AuthStateCache）。"""

from __future__ import annotations

from typing import Protocol

from redis.asyncio import Redis

# 授权 state 的缓存键前缀与有效期（yaml justauth.cache.prefix、timeout: 24h）
STATE_KEY_PREFIX = "social_auth_state:"
STATE_TTL_SECONDS = 24 * 60 * 60
# 登录回传 state 的长度上限（字节）。超过时不查缓存，按 Illegal state 处理
MAX_STATE_BYTES = 128


class StateStore(Protocol):
    """授权 state 的存取。绑定值为「租户:用户类型:平台:社交客户端编号」，consume 只在值与 binding 一致时删除并返回
    True，不一致时既不通过也不消耗。"""

    async def save(self, state: str, binding: str) -> None: ...

    async def consume(self, state: str, binding: str) -> bool: ...


# 原子比较并删除：并发的同一 state 只有一个请求取到
_CONSUME_SCRIPT = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end"


class RedisStateStore:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def save(self, state: str, binding: str) -> None:
        await self._redis.set(STATE_KEY_PREFIX + state, binding, ex=STATE_TTL_SECONDS)

    async def consume(self, state: str, binding: str) -> bool:
        deleted = await self._redis.eval(_CONSUME_SCRIPT, 1, STATE_KEY_PREFIX + state, binding)
        return int(deleted) == 1
