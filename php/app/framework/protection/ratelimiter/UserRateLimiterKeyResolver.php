<?php

declare(strict_types=1);

namespace app\framework\protection\ratelimiter;

use app\framework\protection\KeyContext;
use app\framework\protection\MethodArgs;

/**
 * 用户级别的限流 Key 解析器：方法 + 方法参数 + 用户编号 + 用户类型，再取 MD5。未登录时按 Java 拼成 `null`。
 */
final class UserRateLimiterKeyResolver implements RateLimiterKeyResolver
{
    public function resolve(KeyContext $context, RateLimiterOptions $options): string
    {
        return md5(
            $context->method . MethodArgs::join($context->args)
            . ($context->loginUserId ?? 'null') . ($context->loginUserType ?? 'null'),
        );
    }
}
