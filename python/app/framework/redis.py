"""Redis：按 `redis://[:密码@]主机:端口/库号` 创建 redis-py 的 asyncio 客户端，以及验证码存储的适配。"""

from __future__ import annotations

from urllib.parse import urlsplit

from redis.asyncio import Redis
from redis.asyncio.connection import parse_url


class RedisUrlError(ValueError):
    """连接串格式错误。错误信息只写固定格式说明，不回显原地址。"""


_URL_FORMAT = "Redis 地址格式应为 redis://[:密码@]主机:端口/库号"


def validate_url(raw_url: str) -> None:
    """启动前校验连接串（配置阶段调用，格式错误按配置错误退出）：协议、主机、端口范围，库号为空或非负整数。"""
    try:
        parts = urlsplit(raw_url)
        _ = parts.port
        parse_url(raw_url)
    except ValueError as error:
        raise RedisUrlError(_URL_FORMAT) from error
    if parts.scheme not in ("redis", "rediss") or not parts.hostname:
        raise RedisUrlError(_URL_FORMAT)
    db = parts.path.lstrip("/")
    if db and not (db.isascii() and db.isdigit()):
        raise RedisUrlError(_URL_FORMAT)


def connect(raw_url: str) -> Redis:
    validate_url(raw_url)
    client: Redis = Redis.from_url(raw_url, decode_responses=True, socket_timeout=10, socket_connect_timeout=5)
    return client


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
