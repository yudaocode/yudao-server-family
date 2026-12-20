<?php

declare(strict_types=1);

namespace app\framework\protection\ratelimiter;

use app\framework\protection\KeyContext;

/**
 * 自定义表达式的限流 Key 解析器。
 *
 * 与 Java 的差异：Java 用 SpEL 解析注解里的 keyArg 字符串（变量是方法形参名）。PHP 不内置表达式引擎，
 * 改为由调用方传入闭包，闭包收到实参列表与 options.keyArg，返回 Key；结果直接作为 Key（不取 MD5），
 * 返回 null 时 Key 为 `null`。
 */
final readonly class ExpressionRateLimiterKeyResolver implements RateLimiterKeyResolver
{
    /**
     * @param \Closure(list<mixed>, string): (string|int|\Stringable|null) $expression 参数为方法实参、keyArg
     */
    public function __construct(private \Closure $expression) {}

    public function resolve(KeyContext $context, RateLimiterOptions $options): string
    {
        $value = ($this->expression)($context->args, $options->keyArg);

        return $value === null ? 'null' : (string) $value;
    }
}
