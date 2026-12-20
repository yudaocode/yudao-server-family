<?php

declare(strict_types=1);

namespace tests\Unit\framework\protection;

use app\framework\common\exception\GlobalErrorCode;
use app\framework\protection\enums\TimeUnit;
use app\framework\protection\idempotent\DefaultIdempotentKeyResolver;
use app\framework\protection\idempotent\IdempotentOptions;
use app\framework\protection\ratelimiter\DefaultRateLimiterKeyResolver;
use app\framework\protection\ratelimiter\RateLimiterOptions;
use PHPUnit\Framework\TestCase;

final class OptionsTest extends TestCase
{
    public function testIdempotentDefaultsMatchAnnotation(): void
    {
        $options = new IdempotentOptions();

        self::assertSame(1, $options->timeout);
        self::assertSame(TimeUnit::SECONDS, $options->timeUnit);
        self::assertSame('重复请求，请稍后重试', $options->message);
        self::assertInstanceOf(DefaultIdempotentKeyResolver::class, $options->keyResolver);
        self::assertSame('', $options->keyArg);
        self::assertTrue($options->deleteKeyWhenException);
    }

    public function testRateLimiterDefaultsMatchAnnotation(): void
    {
        $options = new RateLimiterOptions();

        self::assertSame(1, $options->time);
        self::assertSame(TimeUnit::SECONDS, $options->timeUnit);
        self::assertSame(100, $options->count);
        self::assertSame('', $options->message);
        self::assertInstanceOf(DefaultRateLimiterKeyResolver::class, $options->keyResolver);
        self::assertSame('', $options->keyArg);
        self::assertSame(120, (new RateLimiterOptions(time: 2, timeUnit: TimeUnit::MINUTES))->intervalSeconds());
    }

    public function testInvalidValuesRejected(): void
    {
        foreach ([
            static fn() => new IdempotentOptions(timeout: 0),
            static fn() => new RateLimiterOptions(time: 999, timeUnit: TimeUnit::MILLISECONDS),
            static fn() => new RateLimiterOptions(count: 0),
        ] as $make) {
            try {
                $make();
                self::fail('非法配置应当被拒绝');
            } catch (\InvalidArgumentException) {
                self::addToAssertionCount(1);
            }
        }
    }

    public function testErrorCodesMatchJavaGlobalErrorCodeConstants(): void
    {
        self::assertSame(429, GlobalErrorCode::tooManyRequests()->code);
        self::assertSame('请求过于频繁，请稍后重试', GlobalErrorCode::tooManyRequests()->msg);
        self::assertSame(900, GlobalErrorCode::repeatedRequests()->code);
        self::assertSame('重复请求，请稍后重试', GlobalErrorCode::repeatedRequests()->msg);
    }
}
