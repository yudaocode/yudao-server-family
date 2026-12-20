<?php

declare(strict_types=1);

namespace app\framework\protection\ratelimiter;

use app\framework\protection\KeyContext;

/**
 * 限流 Key 解析器，对应 Java RateLimiterKeyResolver；实例直接放进 RateLimiterOptions。
 */
interface RateLimiterKeyResolver
{
    public function resolve(KeyContext $context, RateLimiterOptions $options): string;
}
