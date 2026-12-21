"""对应 Java yudao-spring-boot-starter-protection：限流（ratelimiter）、幂等（idempotent）与共用的 Key 解析。

Python 没有 AOP，注解换成选项值，由路由在业务逻辑之前显式调用（限流 check、幂等 run）。
Java 参照版本里 @RateLimiter、@Idempotent 都没有实际启用的接口（AuthController#smsLogin 的限流是注释掉的），
这里只提供能力；lock4j、signature、desensitize、encrypt、xss 按需再做，首版不提供。
"""

from app.framework.protection.idempotent import IdempotentGuard, IdempotentOptions, RedisIdempotentStore
from app.framework.protection.key import KeyContext, join_args, md5
from app.framework.protection.ratelimiter import RateLimiter, RateLimiterOptions, RedisRateLimiterStore

__all__ = [
    "IdempotentGuard",
    "IdempotentOptions",
    "KeyContext",
    "RateLimiter",
    "RateLimiterOptions",
    "RedisIdempotentStore",
    "RedisRateLimiterStore",
    "join_args",
    "md5",
]
