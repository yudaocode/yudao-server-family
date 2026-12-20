<?php

declare(strict_types=1);

namespace tests\Unit\framework\protection;

use app\framework\common\exception\ServiceException;
use app\framework\protection\enums\TimeUnit;
use app\framework\protection\KeyContext;
use app\framework\protection\ratelimiter\RateLimiter;
use app\framework\protection\ratelimiter\RateLimiterOptions;
use app\framework\protection\ratelimiter\RateLimiterRedisDAO;
use app\framework\protection\ratelimiter\UserRateLimiterKeyResolver;
use app\framework\redis\RedisConnection;
use PHPUnit\Framework\TestCase;

/**
 * 限流的调用约定（键、参数、结果映射、错误码）；令牌桶算法本身在 Integration 套件的真 Redis 上验证。
 */
final class RateLimiterTest extends TestCase
{
    public function testScriptReceivesRedissonKeysAndArguments(): void
    {
        $redis = new ProtectionMemoryRedis();
        $limiter = new RateLimiter(new RateLimiterRedisDAO(RedisConnection::of($redis)));
        $options = new RateLimiterOptions(time: 2, timeUnit: TimeUnit::MINUTES, count: 5, keyResolver: new UserRateLimiterKeyResolver());

        $limiter->check($options, new KeyContext('A::send', ['x'], 3, 2));

        $name = 'rate_limiter:' . md5('A::sendx32');
        self::assertCount(1, $redis->evals);
        self::assertSame([$name, '{' . $name . '}:value', '{' . $name . '}:permits'], $redis->evals[0]['keys']);
        self::assertSame(['5', '120000'], array_slice($redis->evals[0]['args'], 0, 2));
        self::assertSame(8, strlen($redis->evals[0]['args'][2]));
    }

    public function testRejectedUsesDefaultMessageWhenBlank(): void
    {
        $redis = new ProtectionMemoryRedis();
        $redis->evalResult = 1_003;
        $limiter = new RateLimiter(new RateLimiterRedisDAO(RedisConnection::of($redis)));

        foreach (['', '  '] as $blank) {
            try {
                $limiter->check(new RateLimiterOptions(message: $blank), new KeyContext('A::send'));
                self::fail('应当被限流');
            } catch (ServiceException $e) {
                self::assertSame(429, $e->errorCode);
                self::assertSame('请求过于频繁，请稍后重试', $e->errorMsg);
            }
        }
    }

    public function testRejectedUsesAnnotationMessage(): void
    {
        $redis = new ProtectionMemoryRedis();
        $redis->evalResult = 5;
        $limiter = new RateLimiter(new RateLimiterRedisDAO(RedisConnection::of($redis)));

        try {
            $limiter->check(new RateLimiterOptions(message: '慢一点'), new KeyContext('A::send'));
            self::fail('应当被限流');
        } catch (ServiceException $e) {
            self::assertSame([429, '慢一点'], [$e->errorCode, $e->errorMsg]);
        }
    }

    public function testScriptFailureIsNotTreatedAsAllowed(): void
    {
        $redis = new ProtectionMemoryRedis();
        $redis->evalResult = false;
        $limiter = new RateLimiter(new RateLimiterRedisDAO(RedisConnection::of($redis)));

        $this->expectException(\RuntimeException::class);
        $limiter->check(new RateLimiterOptions(), new KeyContext('A::send'));
    }

    public function testKeyHelpersMatchRedisson(): void
    {
        self::assertSame('rate_limiter:abc', RateLimiterRedisDAO::formatKey('abc'));
        self::assertSame('{rate_limiter:abc}:value', RateLimiterRedisDAO::suffixName('rate_limiter:abc', 'value'));
    }
}
