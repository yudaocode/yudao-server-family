"""验证码存储的 Redis 适配。"""

from __future__ import annotations

from redis.asyncio import Redis


class RedisCaptchaStore:
    """framework.captcha 的 `CaptchaStore`（AJ CaptchaCacheService）经 Redis 实现。"""

    def __init__(self, client: Redis) -> None:
        self._client = client

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        await self._client.set(key, value, ex=ttl_seconds)

    async def take(self, key: str) -> str | None:
        """GETDEL：原子地读取并删除，同一个键并发调用时只有一个拿到值。"""
        value = await self._client.getdel(key)
        return None if value is None else str(value)

    async def delete(self, key: str) -> bool:
        return bool(await self._client.delete(key))
