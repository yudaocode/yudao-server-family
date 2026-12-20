<?php

declare(strict_types=1);

namespace app\framework\protection\ratelimiter;

use app\framework\common\exception\GlobalErrorCode;
use app\framework\common\exception\ServiceException;
use app\framework\protection\KeyContext;
use Psr\Log\LoggerInterface;

/**
 * 限流，对应 Java RateLimiterAspect（@Before @RateLimiter 方法）。
 *
 * PHP 没有 AOP，由调用方在业务逻辑之前显式检查：
 *
 *     $rateLimiter->check(new RateLimiterOptions(count: 10, keyResolver: new UserRateLimiterKeyResolver()), new KeyContext(self::class . '::send', [$req], $user->id, $user->userType));
 *
 * 解析 Key 后取 1 个许可，拿不到抛 ServiceException(429, 注解文案；为空时用 TOO_MANY_REQUESTS 的文案)。
 */
final class RateLimiter
{
    public function __construct(
        private readonly RateLimiterRedisDAO $dao,
        private readonly ?LoggerInterface $logger = null,
    ) {}

    public function check(RateLimiterOptions $options, KeyContext $context): void
    {
        $key = $options->keyResolver->resolve($context, $options);

        if (!$this->dao->tryAcquire($key, $options->count, $options->intervalSeconds())) {
            $this->logger?->info('[rateLimiter][方法(' . $context->method . ') 请求过于频繁]');
            $tooManyRequests = GlobalErrorCode::tooManyRequests();
            // Java StrUtil.blankToDefault：空白也使用默认文案
            $message = trim($options->message) === '' ? $tooManyRequests->msg : $options->message;

            throw ServiceException::raw($tooManyRequests->code, $message);
        }
    }
}
