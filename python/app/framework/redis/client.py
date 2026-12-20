"""Redis：按 `redis://[:密码@]主机:端口/库号` 创建 redis-py 的 asyncio 客户端。"""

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
