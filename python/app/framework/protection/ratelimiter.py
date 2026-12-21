"""限流，对应 Java yudao-spring-boot-starter-protection 的 ratelimiter（@RateLimiter + RateLimiterAspect）。

Python 没有 AOP，由路由在业务逻辑之前显式检查：

    await limiter.check(
        RateLimiterOptions(window=timedelta(minutes=1), count=6,
                           key_resolver=expression_key_resolver(lambda args, _: args[0].mobile)),
        KeyContext.from_request(request, "system.AuthController.smsLogin", req),
    )

解析 Key 后取 1 个许可，拿不到抛 ServiceException(429, 选项文案；为空白时用 TOO_MANY_REQUESTS 的文案)。
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Protocol

from redis.asyncio import Redis

from app.framework.common.exception import TOO_MANY_REQUESTS, ServiceException
from app.framework.protection.key import KeyContext, current_node, join_args, md5

logger = logging.getLogger(__name__)

KeyResolver = Callable[[KeyContext, "RateLimiterOptions"], str]


def default_key_resolver(key: KeyContext, _options: RateLimiterOptions) -> str:
    """全局级别：MD5(方法 + 参数)。"""
    return md5(key.method + join_args(key.args))


def user_key_resolver(key: KeyContext, _options: RateLimiterOptions) -> str:
    """用户级别：MD5(方法 + 参数 + 用户编号 + 用户类型)，未登录时拼 null。"""
    return md5(key.method + join_args(key.args) + key.user_part())


def client_ip_key_resolver(key: KeyContext, _options: RateLimiterOptions) -> str:
    """IP 级别：MD5(方法 + 参数 + 客户端 IP)，没有请求时拼 null。"""
    return md5(key.method + join_args(key.args) + key.client_ip_part())


def server_node_key_resolver(node: str = "") -> KeyResolver:
    """节点级别：MD5(方法 + 参数 + 节点标识)；node 为空串时取 `主机地址@进程号`（Hutool SystemUtil）。"""

    def resolve(key: KeyContext, _options: RateLimiterOptions) -> str:
        return md5(key.method + join_args(key.args) + (node or current_node()))

    return resolve


def expression_key_resolver(expression: Callable[[Sequence[object], str], str]) -> KeyResolver:
    """自定义表达式级别。

    与 Java 的差异：Java 用 SpEL 解析 keyArg（变量是方法形参名）；Python 不内置表达式引擎，改为传入函数，
    函数收到方法实参与 options.key_arg，返回值直接作为 Key（不取 MD5，与 Java 一致）。
    """

    def resolve(key: KeyContext, options: RateLimiterOptions) -> str:
        return expression(key.args, options.key_arg)

    return resolve


@dataclass(frozen=True, slots=True)
class RateLimiterOptions:
    """@RateLimiter 的各属性，默认值同注解：每 1 秒 100 次，全局级别。"""

    # 限流窗口（Java time + timeUnit）；按整秒计，与 Java toSeconds 一样舍去不足 1 秒的部分，至少 1 秒
    window: timedelta = timedelta(seconds=1)
    # 窗口内允许的次数
    count: int = 100
    # 请求过快的提示，为空白时用 TOO_MANY_REQUESTS 的文案（StrUtil.blankToDefault）
    message: str = ""
    key_resolver: KeyResolver = field(default=default_key_resolver)
    # 传给表达式解析器的参数
    key_arg: str = ""

    def interval_seconds(self) -> int:
        """窗口秒数（Java timeUnit.toSeconds(time)）。"""
        return int(self.window.total_seconds())

    def validate(self) -> None:
        if self.window < timedelta(seconds=1):
            raise ValueError("限流窗口必须至少 1 秒")
        if self.count < 1:
            raise ValueError("限流次数必须至少 1")


class RateLimiterStore(Protocol):
    """限流的存储，对应 RateLimiterRedisDAO#tryAcquire。"""

    async def try_acquire(self, key: str, count: int, interval_seconds: int) -> bool: ...


class RateLimiter:
    """限流检查，对应 RateLimiterAspect。"""

    def __init__(self, store: RateLimiterStore) -> None:
        self._store = store

    async def check(self, options: RateLimiterOptions, key: KeyContext) -> None:
        """解析 Key 并取 1 个许可；被限流抛 ServiceException(429)，选项不合法、存储失败按系统异常向上抛。"""
        options.validate()
        resolved = options.key_resolver(key, options)
        if await self._store.try_acquire(resolved, options.count, options.interval_seconds()):
            return
        # 只记方法，不记参数：参数可能很长或含敏感输入
        logger.info("[beforePointCut] 请求过于频繁 method=%s", key.method)
        message = options.message if options.message.strip() else TOO_MANY_REQUESTS.msg
        raise ServiceException(TOO_MANY_REQUESTS.code, message)


# Redis 键前缀，对应 Java RateLimiterRedisDAO 的 RATE_LIMITER（rate_limiter:%s）
KEY_PREFIX = "rate_limiter:"

# KEYS：1 配置键、2 value 键、3 permits 键；ARGV：1 count、2 窗口毫秒、3 8 字节随机串
_ACQUIRE_SCRIPT = """
local time = redis.call('time')
local now = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)
local count = tonumber(ARGV[1])
local interval = tonumber(ARGV[2])

-- 1. 不存在则 trySetRate；存在但配置不同则 setRate（清空额度）；两种情况都 expire(窗口)
local rate = redis.call('hget', KEYS[1], 'rate')
if rate == false then
    redis.call('hsetnx', KEYS[1], 'rate', ARGV[1])
    redis.call('hsetnx', KEYS[1], 'interval', ARGV[2])
    redis.call('hsetnx', KEYS[1], 'type', '0')
    redis.call('pexpire', KEYS[1], interval)
else
    local oldInterval = redis.call('hget', KEYS[1], 'interval')
    local oldType = redis.call('hget', KEYS[1], 'type')
    if not (oldType == '0' and tonumber(rate) == count and tonumber(oldInterval) == interval) then
        redis.call('hset', KEYS[1], 'rate', ARGV[1])
        redis.call('hset', KEYS[1], 'interval', ARGV[2])
        redis.call('hset', KEYS[1], 'type', '0')
        redis.call('del', KEYS[2], KEYS[3])
        redis.call('pexpire', KEYS[1], interval)
    end
end

-- 2. tryAcquire(1)：Redisson RRateLimiter 的令牌桶脚本（OVERALL）
local currentValue = redis.call('get', KEYS[2])
local res = 0
if currentValue ~= false then
    local expiredValues = redis.call('zrangebyscore', KEYS[3], 0, now - interval)
    local released = 0
    for i, v in ipairs(expiredValues) do
        local random, permits = struct.unpack('Bc0I', v)
        released = released + permits
    end

    if released > 0 then
        redis.call('zremrangebyscore', KEYS[3], 0, now - interval)
        if tonumber(currentValue) + released > count then
            currentValue = count - redis.call('zcard', KEYS[3])
        else
            currentValue = tonumber(currentValue) + released
        end
        redis.call('set', KEYS[2], currentValue)
    end

    if tonumber(currentValue) < 1 then
        local firstValue = redis.call('zrange', KEYS[3], 0, 0, 'withscores')
        res = 3 + interval - (now - tonumber(firstValue[2]))
    else
        redis.call('zadd', KEYS[3], now, struct.pack('Bc0I', string.len(ARGV[3]), ARGV[3], 1))
        redis.call('decrby', KEYS[2], 1)
    end
else
    redis.call('set', KEYS[2], count)
    redis.call('zadd', KEYS[3], now, struct.pack('Bc0I', string.len(ARGV[3]), ARGV[3], 1))
    redis.call('decrby', KEYS[2], 1)
end

local ttl = redis.call('pttl', KEYS[1])
if ttl > 0 then
    redis.call('pexpire', KEYS[2], ttl)
    redis.call('pexpire', KEYS[3], ttl)
end
return res
"""


def format_key(key: str) -> str:
    """配置键：rate_limiter:{key}。"""
    return KEY_PREFIX + key


def _suffix_name(name: str, suffix: str) -> str:
    """Redisson suffixName：`{name}:suffix`，花括号让三个键落在同一个 Cluster 槽。"""
    return "{" + name + "}:" + suffix


class RedisRateLimiterStore:
    """限流的 Redis 访问，对应 Java RateLimiterRedisDAO（Redisson RRateLimiter，RateType.OVERALL）。

    与 Redisson 用同一套数据结构，可与 Java 节点共享同一个限流器：
    - 配置键 `rate_limiter:{key}`（Hash）：rate=窗口内次数、interval=窗口毫秒、type=0（OVERALL）；
    - 剩余额度键 `{rate_limiter:{key}}:value`（String）；
    - 已发放许可键 `{rate_limiter:{key}}:permits`（ZSET，score 为发放时刻毫秒，
      member 为 struct.pack("Bc0I", 随机串长度, 随机串, 许可数)）。

    Java 是多条命令：getConfig 为空则 trySetRate 并 expire(interval)；配置不同则 setRate（覆盖配置并清空额度）
    并 expire(interval)；最后 tryAcquire() 取 1 个许可。这里合并进一个脚本，整体原子；取许可部分是 Redisson
    的令牌桶脚本。与 Redisson 的差异：当前时刻取 Redis 服务器的 TIME（Redisson 取客户端时间），避免各节点
    时钟不一致；脚本返回 0 表示拿到许可，正数为需要等待的毫秒。
    """

    def __init__(self, client: Redis) -> None:
        self._script = client.register_script(_ACQUIRE_SCRIPT)

    async def try_acquire(self, key: str, count: int, interval_seconds: int) -> bool:
        """在 interval_seconds 秒的窗口内最多放行 count 次，取 1 个许可；拿到为 True，被限流为 False。"""
        name = format_key(key)
        wait = await self._script(
            keys=[name, _suffix_name(name, "value"), _suffix_name(name, "permits")],
            args=[str(count), str(interval_seconds * 1000), secrets.token_bytes(8)],
        )
        return int(wait) == 0
