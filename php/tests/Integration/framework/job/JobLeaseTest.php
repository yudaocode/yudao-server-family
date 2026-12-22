<?php

declare(strict_types=1);

namespace tests\Integration\framework\job;

use app\framework\job\JobLease;
use app\framework\redis\RedisConnection;
use tests\Integration\IntegrationTestCase;

final class JobLeaseTest extends IntegrationTestCase
{
    public function testBusyFireIsConsumedAndOnlyOwnerMayRenewOrRelease(): void
    {
        $redis = self::redis();
        $handler = 'probe' . bin2hex(random_bytes(8));
        $first = new JobLease(RedisConnection::of($redis), $handler, 'a');
        $second = new JobLease(RedisConnection::of($redis), $handler, 'b');
        $last = 'job:{' . $handler . '}:1:last';
        $lock = 'job:{' . $handler . '}:lock';
        $now = (int) $redis->time()[0];
        try {
            self::assertSame('expired', $first->claim(1, $now - 6));
            self::assertSame('early', $first->claim(1, $now + 30));
            self::assertFalse($redis->get($last), '尚早与过期都不记计划时刻');
            self::assertSame('ok', $first->claim(1, $now - 1));
            self::assertSame('duplicate', $second->claim(1, $now - 1));
            self::assertSame('busy', $second->claim(1, $now));
            self::assertSame('busy', $second->claim(1, null));
            self::assertTrue($first->release());
            self::assertSame('duplicate', $second->claim(1, $now));
            self::assertSame('ok', $second->claim(1, null));
            self::assertSame((string) $now, $redis->get($last));
            self::assertFalse($first->renew());
            self::assertFalse($first->release());
            self::assertTrue($second->renew());
            self::assertGreaterThan(25_000, $redis->pttl($lock));
            self::assertTrue($second->release());
        } finally {
            $redis->del($lock, $last);
        }
    }
}
