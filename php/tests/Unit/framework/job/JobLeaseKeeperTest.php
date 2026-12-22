<?php

declare(strict_types=1);

namespace tests\Unit\framework\job;

use app\framework\job\JobLeaseKeeper;
use app\framework\redis\RedisConnection;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;

/**
 * 续租的失锁判断：确认丢失马上终止，Redis 故障在剩余租期充足时继续重试。真实 Redis 上的脚本语义见集成测试 JobLeaseTest。
 */
final class JobLeaseKeeperTest extends TestCase
{
    private float $now = 1000.0;

    private int $calls = 0;

    /** @var mixed eval 的返回值，异常则抛出 */
    private mixed $reply = 'ok';

    private JobLeaseKeeper $keeper;

    protected function setUp(): void
    {
        $redis = $this->createStub(\Redis::class);
        $redis->method('eval')->willReturnCallback(function (): mixed {
            $this->calls++;
            if ($this->reply instanceof \Throwable) {
                throw $this->reply;
            }

            return $this->reply;
        });
        $this->keeper = new JobLeaseKeeper(RedisConnection::of($redis), new NullLogger(), fn(): float => $this->now);
        self::assertSame('ok', $this->keeper->claim('aJob', 1, null));
        self::assertNotNull($this->keeper->token('aJob'));
        $this->reply = 1;
        self::assertSame([], $this->keeper->renew());
    }

    public function testRenewsEveryTenSeconds(): void
    {
        $this->calls = 0;
        for ($i = 0; $i < 300; $i++) {
            $this->now += 0.1;
            self::assertSame([], $this->keeper->renew());
        }
        self::assertThat($this->calls, self::logicalOr(self::identicalTo(2), self::identicalTo(3)));
    }

    public function testConfirmedLossIsReportedAtOnce(): void
    {
        $this->now += 10;
        $this->reply = 0;
        self::assertSame(['aJob'], $this->keeper->renew());
        self::assertNull($this->keeper->token('aJob'));
        self::assertSame([], $this->keeper->renew());
    }

    public function testShortOutageKeepsTheLease(): void
    {
        $this->now += 10;
        $this->reply = new \RedisException('连接断开');
        self::assertSame([], $this->keeper->renew());
        $this->now += 5;
        self::assertSame([], $this->keeper->renew());
        $this->now += 1;
        $this->reply = 1;
        self::assertSame([], $this->keeper->renew());
        // 恢复后重新按完整租期计算
        $this->now += 19;
        $this->reply = new \RedisException('连接断开');
        self::assertSame([], $this->keeper->renew());
        self::assertNotNull($this->keeper->token('aJob'));
    }

    public function testLongOutageStopsBeforeTheLeaseExpires(): void
    {
        $this->reply = new \RedisException('连接断开');
        $lostAt = null;
        for ($i = 1; $i <= 300 && $lostAt === null; $i++) {
            $this->now = 1000 + $i / 10;
            if ($this->keeper->renew() === ['aJob']) {
                $lostAt = $this->now - 1000;
            }
        }
        self::assertNotNull($lostAt);
        self::assertGreaterThanOrEqual(20.0, $lostAt);
        self::assertLessThan(22.0, $lostAt, '至少留 8 秒让执行进程在租期内退出');
    }

    public function testOutageDoesNotCallRedisForEveryClaim(): void
    {
        $this->reply = new \RedisException('连接断开');
        $this->calls = 0;
        foreach (['bJob', 'cJob', 'dJob'] as $handler) {
            self::assertSame('error', $this->keeper->claim($handler, 1, 1000));
        }
        self::assertSame(1, $this->calls);
        $this->now += 1;
        $this->reply = 'ok';
        self::assertSame('ok', $this->keeper->claim('bJob', 1, 1000));
    }
}
