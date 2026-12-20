<?php

declare(strict_types=1);

namespace app\framework\protection\idempotent;

use app\framework\protection\KeyContext;
use app\framework\protection\MethodArgs;

/**
 * 用户级别的幂等 Key 解析器：方法 + 方法参数 + 用户编号 + 用户类型，再取 MD5。未登录时用户编号、类型按 Java 拼成 `null`。
 */
final class UserIdempotentKeyResolver implements IdempotentKeyResolver
{
    public function resolve(KeyContext $context, IdempotentOptions $options): string
    {
        return md5(
            $context->method . MethodArgs::join($context->args)
            . ($context->loginUserId ?? 'null') . ($context->loginUserType ?? 'null'),
        );
    }
}
