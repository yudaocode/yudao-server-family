<?php

declare(strict_types=1);

namespace tests\Unit\framework\config;

use app\framework\config\YudaoConfig;
use PHPUnit\Framework\TestCase;

final class PushConfigTest extends TestCase
{
    private const array BASE = [
        'YUDAO_DATABASE_URL' => 'mysql://root:p@db/yudao',
        'YUDAO_REDIS_URL' => 'redis://cache',
    ];

    public function testDefaults(): void
    {
        $config = YudaoConfig::fromEnv(self::BASE);

        self::assertTrue($config->webSocketEnable);
        self::assertFalse($config->sseEnable);
        self::assertSame(25000, $config->sseHeartbeatIntervalMillis);
        self::assertSame(25000, $config->pushRecheckIntervalMillis);
        self::assertSame('127.0.0.1:9502', $config->gatewayListen);
        self::assertSame('127.0.0.1', $config->channelListenHost);
        self::assertSame(2206, $config->channelPort);
    }

    public function testOverrides(): void
    {
        $config = YudaoConfig::fromEnv(self::BASE + [
            'YUDAO_WEBSOCKET_ENABLE' => 'false',
            'YUDAO_SSE_ENABLE' => 'true',
            'YUDAO_SSE_HEARTBEAT_INTERVAL' => '1s',
            'YUDAO_PUSH_RECHECK_INTERVAL' => '1500',
            'YUDAO_GATEWAY_LISTEN' => '0.0.0.0:9600',
            'YUDAO_CHANNEL_PORT' => '2300',
        ]);

        self::assertFalse($config->webSocketEnable);
        self::assertTrue($config->sseEnable);
        self::assertSame(1000, $config->sseHeartbeatIntervalMillis);
        self::assertSame(1500, $config->pushRecheckIntervalMillis);
        self::assertSame('0.0.0.0:9600', $config->gatewayListen);
        self::assertSame(2300, $config->channelPort);
    }

    public function testDurationUnits(): void
    {
        self::assertSame(500, YudaoConfig::parseDurationMillis('X', '500ms', 1));
        self::assertSame(120_000, YudaoConfig::parseDurationMillis('X', '2m', 1));
        self::assertSame(3_600_000, YudaoConfig::parseDurationMillis('X', '1h', 1));
        self::assertSame(7, YudaoConfig::parseDurationMillis('X', '', 7));
    }

    /**
     * @return iterable<string, array{string}>
     */
    public static function invalidDurations(): iterable
    {
        yield 'zero' => ['0s'];
        yield 'negative' => ['-1s'];
        yield 'unknown unit' => ['5w'];
        yield 'decimal' => ['1.5s'];
    }

    #[\PHPUnit\Framework\Attributes\DataProvider('invalidDurations')]
    public function testInvalidDuration(string $value): void
    {
        $this->expectException(\RuntimeException::class);
        YudaoConfig::parseDurationMillis('YUDAO_SSE_HEARTBEAT_INTERVAL', $value, 1);
    }

    public function testInvalidListenAndPort(): void
    {
        foreach (['YUDAO_GATEWAY_LISTEN' => '9502', 'YUDAO_CHANNEL_PORT' => '70000'] as $name => $value) {
            try {
                YudaoConfig::fromEnv(self::BASE + [$name => $value]);
                self::fail($name . ' 应该被拒绝');
            } catch (\RuntimeException $e) {
                self::assertStringStartsWith($name, $e->getMessage());
            }
        }
    }
}
