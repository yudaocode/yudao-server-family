<?php

declare(strict_types=1);

namespace app\framework\protection\idempotent;

use app\framework\protection\KeyContext;

/**
 * 幂等 Key 解析器，对应 Java IdempotentKeyResolver。
 *
 * Java 按注解里的 Class 在容器里找实例；PHP 没有注解，直接把实例放进 IdempotentOptions。
 */
interface IdempotentKeyResolver
{
    public function resolve(KeyContext $context, IdempotentOptions $options): string;
}
