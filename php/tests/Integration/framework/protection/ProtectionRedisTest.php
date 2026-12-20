<?php

declare(strict_types=1);

namespace tests\Integration\framework\protection;

use app\framework\common\exception\ServiceException;
use app\framework\protection\idempotent\Idempotent;
use app\framework\protection\idempotent\IdempotentOptions;
use app\framework\protection\idempotent\IdempotentRedisDAO;
use app\framework\protection\KeyContext;
use app\framework\protection\ratelimiter\RateLimiter;
use app\framework\protection\ratelimiter\RateLimiterOptions;
use app\framework\protection\ratelimiter\RateLimiterRedisDAO;
use app\framework\redis\RedisConnection;
use tests\Integration\IntegrationTestCase;

/**
 * 幂等与限流（真 Redis）：SET NX 的互斥与到期、令牌桶的放行次数、窗口回收、配置变更重置、键与过期时间同 Redisson。
 */
final class ProtectionRedisTest extends IntegrationTestCase
{
    public function testIdempotentExclusionExpiryAndRollback(): void
    {
        $idempotent = new Idempotent(new IdempotentRedisDAO(self::make(RedisConnection::class)));
        $context = new KeyContext('IT::idem', [self::suffix()]);
        $options = new IdempotentOptions();
        $key = IdempotentRedisDAO::formatKey($options->keyResolver->resolve($context, $options));

        self::assertSame('first', $idempotent->run($options, $context, static fn(): string => 'first'));
        self::assertSame('', self::redis()->get($key));
        $ttl = self::redis()->pttl($key);
        self::assertTrue($ttl > 0 && $ttl <= 1_000);
        try {
            $idempotent->run($options, $context, static fn(): string => 'second');
            self::fail('窗口内的重复请求应当被拒绝');
        } catch (ServiceException $e) {
            self::assertSame(900, $e->errorCode);
        }

        usleep(1_200_000);
        self::assertSame('third', $idempotent->run($options, $context, static fn(): string => 'third'));

        // 失败回滚：异常后 Key 被删除，立即可重试
        $other = new KeyContext('IT::idem', [self::suffix()]);
        try {
            $failing = self::failing('boom');
            $idempotent->run($options, $other, $failing);
            self::fail('应当抛出业务异常');
        } catch (\DomainException) {
            self::assertSame(0, self::redis()->exists(IdempotentRedisDAO::formatKey($options->keyResolver->resolve($other, $options))));
        }
        self::assertSame('retry', $idempotent->run($options, $other, static fn(): string => 'retry'));
    }

    public function testRateLimiterAllowsCountThenRejectsAndRecoversAfterWindow(): void
    {
        $limiter = new RateLimiter(new RateLimiterRedisDAO(self::make(RedisConnection::class)));
        $context = new KeyContext('IT::rate', [self::suffix()]);
        $options = new RateLimiterOptions(time: 2, count: 3, message: '慢一点');
        $name = RateLimiterRedisDAO::formatKey($options->keyResolver->resolve($context, $options));

        for ($i = 0; $i < 3; $i++) {
            $limiter->check($options, $context);
        }
        try {
            $limiter->check($options, $context);
            self::fail('第 4 次应当被限流');
        } catch (ServiceException $e) {
            self::assertSame([429, '慢一点'], [$e->errorCode, $e->errorMsg]);
        }

        // 与 Redisson 相同的数据结构
        self::assertSame(['rate' => '3', 'interval' => '2000', 'type' => '0'], self::redis()->hGetAll($name));
        self::assertSame('0', self::redis()->get('{' . $name . '}:value'));
        self::assertSame(3, self::redis()->zCard('{' . $name . '}:permits'));
        $ttl = self::redis()->pttl($name);
        self::assertTrue($ttl > 0 && $ttl <= 2_000);
        $valueTtl = self::redis()->pttl('{' . $name . '}:value');
        self::assertTrue($valueTtl > 0 && $valueTtl <= 2_000);

        // 窗口过后许可回收
        usleep(2_300_000);
        $limiter->check($options, $context);
    }

    public function testChangingConfigResetsTheLimiter(): void
    {
        $limiter = new RateLimiter(new RateLimiterRedisDAO(self::make(RedisConnection::class)));
        $context = new KeyContext('IT::rate-config', [self::suffix()]);
        $strict = new RateLimiterOptions(time: 10, count: 1);
        $limiter->check($strict, $context);
        try {
            $limiter->check($strict, $context);
            self::fail('count=1 的第 2 次应当被限流');
        } catch (ServiceException) {
            self::addToAssertionCount(1);
        }

        // 配置变化：像 Redisson setRate 一样清空额度后重新计数
        $relaxed = new RateLimiterOptions(time: 10, count: 2);
        $limiter->check($relaxed, $context);
        $limiter->check($relaxed, $context);
        $this->expectException(ServiceException::class);
        $limiter->check($relaxed, $context);
    }

    public function testDistinctKeysAreIndependent(): void
    {
        $limiter = new RateLimiter(new RateLimiterRedisDAO(self::make(RedisConnection::class)));
        $options = new RateLimiterOptions(time: 10, count: 1);
        $suffix = self::suffix();

        $limiter->check($options, new KeyContext('IT::rate-key', [$suffix, 'a']));
        $limiter->check($options, new KeyContext('IT::rate-key', [$suffix, 'b']));
        $this->expectException(ServiceException::class);
        $limiter->check($options, new KeyContext('IT::rate-key', [$suffix, 'a']));
    }

    /**
     * @return \Closure(): string
     */
    private static function failing(string $message): \Closure
    {
        return static function () use ($message): string {
            throw new \DomainException($message);
        };
    }
}
