<?php

declare(strict_types=1);

namespace tests\Unit\framework\protection;

use app\framework\common\exception\ServiceException;
use app\framework\protection\enums\TimeUnit;
use app\framework\protection\idempotent\Idempotent;
use app\framework\protection\idempotent\IdempotentOptions;
use app\framework\protection\idempotent\IdempotentRedisDAO;
use app\framework\protection\KeyContext;
use app\framework\redis\RedisConnection;
use PHPUnit\Framework\TestCase;

final class IdempotentTest extends TestCase
{
    public function testFirstCallRunsAndKeepsKey(): void
    {
        $redis = new ProtectionMemoryRedis();
        $idempotent = new Idempotent(new IdempotentRedisDAO(RedisConnection::of($redis)));
        $context = new KeyContext('A::create', ['x']);

        $result = $idempotent->run(new IdempotentOptions(timeout: 2, timeUnit: TimeUnit::SECONDS), $context, static fn(): string => 'ok');

        self::assertSame('ok', $result);
        self::assertSame(['idempotent:' . md5('A::createx') => 2_000], $redis->data);
    }

    public function testRepeatedRequestIsRejectedWithAnnotationMessage(): void
    {
        $redis = new ProtectionMemoryRedis();
        $idempotent = new Idempotent(new IdempotentRedisDAO(RedisConnection::of($redis)));
        $context = new KeyContext('A::create', ['x']);
        $options = new IdempotentOptions(message: '正在处理');
        $idempotent->run($options, $context, static fn(): int => 1);

        $ran = false;
        try {
            $idempotent->run($options, $context, static function () use (&$ran): int {
                $ran = true;

                return 2;
            });
            self::fail('重复请求应当被拒绝');
        } catch (ServiceException $e) {
            self::assertSame(900, $e->errorCode);
            self::assertSame('正在处理', $e->errorMsg);
        }
        self::assertFalse($ran);
        // 不同参数是另一个 Key
        self::assertSame(3, $idempotent->run($options, new KeyContext('A::create', ['y']), static fn(): int => 3));
    }

    public function testExceptionDeletesKeyAndIsRethrown(): void
    {
        $redis = new ProtectionMemoryRedis();
        $idempotent = new Idempotent(new IdempotentRedisDAO(RedisConnection::of($redis)));
        $context = new KeyContext('A::create');

        try {
            $failing = self::failing('业务失败');
            $idempotent->run(new IdempotentOptions(), $context, $failing);
            self::fail('应当抛出业务异常');
        } catch (\DomainException $e) {
            self::assertSame('业务失败', $e->getMessage());
        }
        self::assertSame([], $redis->data);
        self::assertSame(5, $idempotent->run(new IdempotentOptions(), $context, static fn(): int => 5));
    }

    public function testExceptionKeepsKeyWhenDeleteDisabled(): void
    {
        $redis = new ProtectionMemoryRedis();
        $idempotent = new Idempotent(new IdempotentRedisDAO(RedisConnection::of($redis)));

        try {
            $failing = self::failing('x');
            $idempotent->run(new IdempotentOptions(deleteKeyWhenException: false), new KeyContext('A::create'), $failing);
            self::fail('应当抛出业务异常');
        } catch (\DomainException) {
            self::assertCount(1, $redis->data);
        }
    }

    public function testMillisecondTimeoutUsesPx(): void
    {
        $redis = new ProtectionMemoryRedis();
        $idempotent = new Idempotent(new IdempotentRedisDAO(RedisConnection::of($redis)));
        $idempotent->run(new IdempotentOptions(timeout: 500, timeUnit: TimeUnit::MILLISECONDS), new KeyContext('A::m'), static fn(): null => null);

        self::assertSame([500], array_values($redis->data));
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
