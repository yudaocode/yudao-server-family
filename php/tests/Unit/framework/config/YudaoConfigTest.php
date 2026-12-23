<?php

declare(strict_types=1);

namespace tests\Unit\framework\config;

use app\framework\config\YudaoConfig;
use app\framework\security\Authorization;
use PHPUnit\Framework\TestCase;

final class YudaoConfigTest extends TestCase
{
    public function testFromEnvDefaults(): void
    {
        $config = YudaoConfig::fromEnv([
            'YUDAO_DATABASE_URL' => 'mysql://root:p%40ss@db:3307/ruoyi-vue-pro',
            'YUDAO_REDIS_URL' => 'redis://:secret@cache:6380/2',
        ]);

        self::assertSame(['scheme' => 'mysql', 'host' => 'db', 'port' => 3307, 'user' => 'root', 'password' => 'p@ss', 'database' => 'ruoyi-vue-pro'], $config->database);
        self::assertSame(['host' => 'cache', 'port' => 6380, 'user' => null, 'password' => 'secret', 'database' => 2], $config->redis);
        self::assertSame('Asia/Shanghai', $config->timeZone);
        self::assertTrue($config->captchaEnable);
        self::assertSame('blockPuzzle', $config->captchaType);
        self::assertSame('芋道源码', $config->captchaWaterMark);
        self::assertSame(0, (int) $config->now()->format('u') % 1000);
    }

    public function testPostgresAndFlags(): void
    {
        $config = YudaoConfig::fromEnv([
            'YUDAO_DATABASE_URL' => 'postgres://u:p@pg/yudao',
            'YUDAO_REDIS_URL' => 'redis://cache',
            'YUDAO_CAPTCHA_ENABLE' => 'F',
            'YUDAO_CAPTCHA_TYPE' => 'clickWord',
        ]);

        self::assertSame('pgsql', $config->database['scheme']);
        self::assertSame(5432, $config->database['port']);
        self::assertNull($config->redis['password']);
        self::assertFalse($config->captchaEnable);
        self::assertSame('clickWord', $config->captchaType);
    }

    public function testSqlServer(): void
    {
        self::assertSame(
            ['scheme' => 'sqlsrv', 'host' => 'db', 'port' => 1433, 'user' => 'u', 'password' => 'p}1', 'database' => 'yudao', 'encrypt' => true, 'trustServerCertificate' => false],
            YudaoConfig::parseDatabaseUrl('sqlserver://u:p%7D1@db/yudao'),
        );
        $config = YudaoConfig::parseDatabaseUrl('sqlserver://u:p@db:1434/yudao?encrypt=false&trustServerCertificate=true');
        self::assertSame([1434, false, true], [$config['port'], $config['encrypt'] ?? null, $config['trustServerCertificate'] ?? null]);
    }

    public function testRejectsBadValues(): void
    {
        $base = ['YUDAO_DATABASE_URL' => 'mysql://u:p@db/x', 'YUDAO_REDIS_URL' => 'redis://cache'];
        foreach ([
            [],
            ['YUDAO_DATABASE_URL' => 'mysql://u:p@db/x'],
            $base + ['YUDAO_CAPTCHA_ENABLE' => 'yes'],
            $base + ['YUDAO_CAPTCHA_TYPE' => 'slider'],
            $base + ['YUDAO_TIME_ZONE' => 'Mars/Base'],
            ['YUDAO_DATABASE_URL' => 'sqlite:///x', 'YUDAO_REDIS_URL' => 'redis://cache'],
            ['YUDAO_DATABASE_URL' => 'sqlserver://u:p@db/x?encrypt=yes', 'YUDAO_REDIS_URL' => 'redis://cache'],
            ['YUDAO_DATABASE_URL' => 'mysql://u:p@db/x', 'YUDAO_REDIS_URL' => 'redis://cache/a'],
        ] as $env) {
            try {
                YudaoConfig::fromEnv($env);
                self::fail('应当失败：' . json_encode($env));
            } catch (\RuntimeException $e) {
                self::assertStringStartsWith('YUDAO_', ltrim(str_replace('缺少 ', '', $e->getMessage())));
            }
        }
    }

    public function testObtainAuthorization(): void
    {
        self::assertSame('abc', Authorization::obtain('Bearer abc ', 'p'));
        self::assertSame('p', Authorization::obtain('', 'p'));
        self::assertSame('raw', Authorization::obtain('raw', ''));
        self::assertSame('', Authorization::obtain(' ', ''));
        self::assertSame('x', Authorization::obtain('foo Bearer  x', ''));
    }
}
