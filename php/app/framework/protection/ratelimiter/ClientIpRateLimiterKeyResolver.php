<?php

declare(strict_types=1);

namespace app\framework\protection\ratelimiter;

use app\framework\protection\KeyContext;
use app\framework\protection\MethodArgs;

/**
 * IP 级别的限流 Key 解析器：方法 + 方法参数 + 客户端 IP，再取 MD5。没有请求时 IP 按 Java 拼成 `null`。
 */
final class ClientIpRateLimiterKeyResolver implements RateLimiterKeyResolver
{
    public function resolve(KeyContext $context, RateLimiterOptions $options): string
    {
        return md5($context->method . MethodArgs::join($context->args) . ($context->clientIp ?? 'null'));
    }
}
