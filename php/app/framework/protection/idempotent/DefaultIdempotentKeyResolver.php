<?php

declare(strict_types=1);

namespace app\framework\protection\idempotent;

use app\framework\protection\KeyContext;
use app\framework\protection\MethodArgs;

/**
 * 默认（全局级别）幂等 Key 解析器：方法 + 方法参数，再取 MD5 避免 Key 过长。
 */
final class DefaultIdempotentKeyResolver implements IdempotentKeyResolver
{
    public function resolve(KeyContext $context, IdempotentOptions $options): string
    {
        return md5($context->method . MethodArgs::join($context->args));
    }
}
