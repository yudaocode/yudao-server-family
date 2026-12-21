"""幂等，对应 Java yudao-spring-boot-starter-protection 的 idempotent（@Idempotent + IdempotentAspect）。

Python 没有 AOP，由路由把业务逻辑包一层：

    result = await guard.run(
        IdempotentOptions(timeout=timedelta(seconds=5)),
        KeyContext.from_request(request, "system.UserController.create", req),
        lambda: service.create(req),
    )

流程与 Java 一致：解析 Key，SET NX 加锁；已存在抛 ServiceException(900, 选项文案)；成功则执行业务，
抛出异常（含取消）且 delete_key_when_exception 为 True 时删除 Key 再原样抛出。成功不删 Key，到期自然失效。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Protocol

from redis.asyncio import Redis

from app.framework.common.exception import REPEATED_REQUESTS, ServiceException
from app.framework.protection.key import KeyContext, join_args, md5

logger = logging.getLogger(__name__)

KeyResolver = Callable[[KeyContext, "IdempotentOptions"], str]


def default_key_resolver(key: KeyContext, _options: IdempotentOptions) -> str:
    """全局级别：MD5(方法 + 参数)。"""
    return md5(key.method + join_args(key.args))


def user_key_resolver(key: KeyContext, _options: IdempotentOptions) -> str:
    """用户级别：MD5(方法 + 参数 + 用户编号 + 用户类型)，未登录时拼 null。"""
    return md5(key.method + join_args(key.args) + key.user_part())


def expression_key_resolver(expression: Callable[[Sequence[object], str], str]) -> KeyResolver:
    """自定义表达式级别。

    与 Java 的差异：Java 用 SpEL 解析 keyArg；Python 改为传入函数，收到方法实参与 options.key_arg，
    返回值直接作为 Key（不取 MD5）。
    """

    def resolve(key: KeyContext, options: IdempotentOptions) -> str:
        return expression(key.args, options.key_arg)

    return resolve


@dataclass(frozen=True, slots=True)
class IdempotentOptions:
    """@Idempotent 的各属性，默认值同注解。"""

    # 幂等超时（Java timeout + timeUnit），超过它请求还是会进来；按毫秒计，至少 1 毫秒
    timeout: timedelta = timedelta(seconds=1)
    # 正在执行中的提示（注解默认即 REPEATED_REQUESTS 的文案，显式给空串时与 Java 一样原样使用）
    message: str = REPEATED_REQUESTS.msg
    key_resolver: KeyResolver = field(default=default_key_resolver)
    # 传给表达式解析器的参数
    key_arg: str = ""
    # 业务异常时是否删除 Key（Java deleteKeyWhenException），默认删除，避免下次请求无法执行
    delete_key_when_exception: bool = True

    def timeout_millis(self) -> int:
        return int(self.timeout / timedelta(milliseconds=1))

    def validate(self) -> None:
        if self.timeout_millis() < 1:
            raise ValueError("幂等超时时间必须至少 1 毫秒")


class IdempotentStore(Protocol):
    """幂等的存储，对应 IdempotentRedisDAO。"""

    async def set_if_absent(self, key: str, timeout_millis: int) -> bool: ...

    async def delete(self, key: str) -> None: ...


class IdempotentGuard:
    """幂等检查，对应 IdempotentAspect。"""

    def __init__(self, store: IdempotentStore) -> None:
        self._store = store

    async def run[T](self, options: IdempotentOptions, key: KeyContext, body: Callable[[], Awaitable[T]]) -> T:
        """加锁后执行 body。重复请求抛 ServiceException(900)；选项不合法、存储失败按系统异常向上抛，body 不执行。"""
        options.validate()
        resolved = options.key_resolver(key, options)
        # 1. 锁定 Key
        if not await self._store.set_if_absent(resolved, options.timeout_millis()):
            # 只记方法，不记参数：参数可能很长或含敏感输入
            logger.info("[aroundPointCut] 存在重复请求 method=%s", key.method)
            raise ServiceException(REPEATED_REQUESTS.code, options.message)
        # 2. 执行逻辑；3. 异常（含取消）时删除 Key（参考美团 GTIS 思路）
        try:
            return await body()
        except BaseException:
            if options.delete_key_when_exception:
                await self._delete_quietly(resolved)
            raise

    async def _delete_quietly(self, key: str) -> None:
        """与 Java 的差异：删除 Key 失败（Redis 故障）只记日志，不覆盖业务异常；请求被取消时也删完再抛。"""
        try:
            await asyncio.shield(self._store.delete(key))
        except Exception:
            logger.warning("[aroundPointCut] 删除幂等 Key 失败", exc_info=True)


# Redis 键前缀，对应 Java IdempotentRedisDAO 的 IDEMPOTENT（idempotent:%s）
KEY_PREFIX = "idempotent:"


def format_key(key: str) -> str:
    """幂等键：idempotent:{key}。"""
    return KEY_PREFIX + key


class RedisIdempotentStore:
    """幂等的 Redis 访问，对应 Java IdempotentRedisDAO：键 `idempotent:{key}`，值为空串，SET NX 带过期时间。"""

    def __init__(self, client: Redis) -> None:
        self._client = client

    async def set_if_absent(self, key: str, timeout_millis: int) -> bool:
        """不存在才写入（SET NX PX），写入为 True，已存在为 False。"""
        return bool(await self._client.set(format_key(key), "", nx=True, px=timeout_millis))

    async def delete(self, key: str) -> None:
        await self._client.delete(format_key(key))
