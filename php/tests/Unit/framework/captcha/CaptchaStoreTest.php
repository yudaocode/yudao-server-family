<?php

declare(strict_types=1);

namespace tests\Unit\framework\captcha;

use app\framework\captcha\CaptchaStore;
use app\framework\redis\RedisConnection;
use PHPUnit\Framework\TestCase;

final class CaptchaStoreTest extends TestCase
{
    public function testUnconfirmedWriteFails(): void
    {
        $redis = new MemoryRedis();
        $redis->failWrites = true;
        $store = new CaptchaStore(RedisConnection::of($redis));
        foreach ([static fn() => $store->saveChallenge('t', 'v'), static fn() => $store->saveTicket('s', 't')] as $call) {
            try {
                $call();
                self::fail('SETEX 没有确认时应当失败');
            } catch (\RuntimeException $e) {
                self::assertSame('写入验证码失败', $e->getMessage());
            }
        }
    }
}
