<?php

declare(strict_types=1);

namespace app\framework\protection;

/**
 * 解析幂等、限流 Key 所需的调用信息，对应 Java 的 JoinPoint 加上 WebFrameworkUtils、ServletUtils 取到的请求信息。
 *
 * PHP 没有 AOP，由调用方在入口处填好：
 * - method 对应 Java `joinPoint.getSignature().toString()`，同一个方法必须始终传同一个字符串，建议 `类名::方法名`。
 * - args 是方法实参（与 Java 一样，参与 Key 的拼接）。
 * - 登录用户、客户端 IP 在未登录、没有请求时为 null，拼进 Key 时与 Java 一样得到 `null`。
 */
final readonly class KeyContext
{
    /**
     * @param list<mixed> $args
     */
    public function __construct(
        public string $method,
        public array $args = [],
        public ?int $loginUserId = null,
        public ?int $loginUserType = null,
        public ?string $clientIp = null,
    ) {}
}
