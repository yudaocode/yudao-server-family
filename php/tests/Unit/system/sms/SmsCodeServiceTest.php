<?php

declare(strict_types=1);

namespace tests\Unit\system\sms;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\enums\DbType;
use app\framework\redis\RedisConnection;
use app\framework\tenant\TenantScope;
use app\system\sms\SmsCodeRepository;
use app\system\sms\SmsCodeService;
use app\system\sms\SmsSendService;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;
use think\db\PDOConnection;
use think\db\Query;

/**
 * OceanBase 的签发顺序：命名锁之外，先在事务里占用手机号对应的主键，再读最新一条。真库上的并发由公共用例
 * test_concurrent_send_for_same_mobile 覆盖。
 */
final class SmsCodeServiceTest extends TestCase
{
    public function testOceanBaseReadsLastCodeAfterTakingRowLock(): void
    {
        self::assertSame(
            ['GET_LOCK', 'SET TRANSACTION ISOLATION', 'begin', 'INSERT INTO system_sms_code', 'DELETE FROM system_sms_code', 'read', 'rollback', 'RELEASE_LOCK'],
            $this->send('5.7.25-OceanBase_CE-v4.4.2.1'),
        );
    }

    public function testMySqlOnlyUsesNamedLock(): void
    {
        self::assertSame(['GET_LOCK', 'read', 'RELEASE_LOCK'], $this->send('8.4.13'));
    }

    /**
     * 该手机号刚签发过一条，应报发送过于频繁。返回经过的步骤。
     *
     * @return list<string>
     */
    private function send(string $version): array
    {
        $config = YudaoConfig::fromEnv([
            'YUDAO_DATABASE_URL' => 'mysql://test:test@localhost/test',
            'YUDAO_REDIS_URL' => 'redis://localhost/0',
        ]);
        $steps = [];
        $conn = $this->createStub(PDOConnection::class);
        // OceanBase 用 mysql:// 连接，类型与 MySQL 相同
        $conn->method('getConfig')->willReturnCallback(static fn(string $name = ''): string => $name === 'type' ? DbType::MY_SQL : '');
        $conn->method('newQuery')->willReturnCallback(static fn() => (new Query($conn))->setOption('filter', []));
        $conn->method('query')->willReturnCallback(static function (string $sql) use (&$steps, $version): array {
            if (str_contains($sql, 'VERSION()')) {
                return [['version' => $version]];
            }
            $steps[] = str_contains($sql, 'RELEASE_LOCK') ? 'RELEASE_LOCK' : 'GET_LOCK';

            return [['locked' => 1, 'released' => 1]];
        });
        $conn->method('execute')->willReturnCallback(static function (string $sql) use (&$steps): int {
            $steps[] = implode(' ', array_slice(explode(' ', $sql), 0, 3));

            return 1;
        });
        $conn->method('startTrans')->willReturnCallback(static function () use (&$steps): void {
            $steps[] = 'begin';
        });
        $conn->method('rollback')->willReturnCallback(static function () use (&$steps): void {
            $steps[] = 'rollback';
        });
        $conn->method('select')->willReturnCallback(static function () use (&$steps, $config): array {
            $steps[] = 'read';

            return [[
                'id' => 9, 'mobile' => '13900000000', 'code' => '123456', 'scene' => 21, 'today_index' => 1, 'used' => 0,
                'create_time' => $config->now()->format('Y-m-d H:i:s'), 'tenant_id' => 1,
            ]];
        });
        // 报错之前用不到发送与 Redis
        $sender = (new \ReflectionClass(SmsSendService::class))->newInstanceWithoutConstructor();
        $service = new SmsCodeService($conn, new SmsCodeRepository($config), $sender, new RedisConnection($config), $config, new NullLogger());
        try {
            $service->sendSmsCode(TenantScope::of(1), null, '13900000000', 21, '127.0.0.1');
            self::fail('应当报发送过于频繁');
        } catch (ServiceException $e) {
            self::assertSame(1_002_014_005, $e->errorCode);
        }

        return $steps;
    }
}
