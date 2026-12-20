<?php

declare(strict_types=1);

namespace app\framework\protection\ratelimiter;

use app\framework\protection\KeyContext;
use app\framework\protection\MethodArgs;

/**
 * Server 节点级别的限流 Key 解析器：方法 + 方法参数 + `主机地址@进程号`，再取 MD5。
 *
 * 节点标识默认取本机主机名解析出的地址与当前进程号（Java 取 Hutool SystemUtil 的主机地址与 JVM 进程号）。
 * 注意 PHP-FPM 每个 Worker 是独立进程，所以这里是 Worker 级别；常驻进程（网关、定时调度）则与 Java 一致。
 * 测试可传入固定的节点标识。
 */
final class ServerNodeRateLimiterKeyResolver implements RateLimiterKeyResolver
{
    public function __construct(private readonly ?string $serverNode = null) {}

    public function resolve(KeyContext $context, RateLimiterOptions $options): string
    {
        return md5($context->method . MethodArgs::join($context->args) . ($this->serverNode ?? self::currentNode()));
    }

    private static function currentNode(): string
    {
        $host = gethostname();
        $address = $host === false ? '127.0.0.1' : gethostbyname($host);

        return $address . '@' . getmypid();
    }
}
