<?php

declare(strict_types=1);

namespace app\framework\protection\ratelimiter;

use app\framework\protection\KeyContext;
use app\framework\protection\MethodArgs;

/**
 * 默认（全局级别）限流 Key 解析器：方法 + 方法参数，再取 MD5。
 */
final class DefaultRateLimiterKeyResolver implements RateLimiterKeyResolver
{
    public function resolve(KeyContext $context, RateLimiterOptions $options): string
    {
        return md5($context->method . MethodArgs::join($context->args));
    }
}
