<?php

declare(strict_types=1);

namespace tests\Unit\infra\job;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\enums\DbType;
use app\framework\job\JobControlClient;
use app\framework\job\JobHandler;
use app\framework\job\JobHandlerRegistry;
use app\infra\job\JobRepository;
use app\infra\job\JobSaveReqVO;
use app\infra\job\JobService;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;
use think\db\PDOConnection;
use think\db\Query;

/**
 * OceanBase 的保存顺序：先占用处理器名对应的主键，再查重、写入。真库上的并发由集成测试覆盖。
 */
final class JobServiceTest extends TestCase
{
    public function testOceanBaseCreatesFirstJobInEmptyTable(): void
    {
        $this->createJob(false);
    }

    public function testOceanBaseChecksDuplicateAfterTakingRowLock(): void
    {
        $this->createJob(true);
    }

    private function createJob(bool $duplicate): void
    {
        $config = YudaoConfig::fromEnv([
            'YUDAO_DATABASE_URL' => 'mysql://test:test@localhost/test',
            'YUDAO_REDIS_URL' => 'redis://localhost/0',
        ]);
        $logger = new NullLogger();
        $conn = $this->createMock(PDOConnection::class);
        // OceanBase 用 mysql:// 连接，类型与 MySQL 相同
        $conn->method('getConfig')->willReturnCallback(static fn(string $name = ''): string => $name === 'type' ? DbType::MY_SQL : '');
        $conn->method('newQuery')->willReturnCallback(static fn() => (new Query($conn))->setOption('filter', []));
        $steps = [];
        $lockIds = [];
        $conn->method('query')->willReturn([['version' => '5.7.25-OceanBase_CE-v4.4.2.1']]);
        $conn->method('execute')->willReturnCallback(static function (string $sql, array $bind = []) use (&$steps, &$lockIds): int {
            $steps[] = implode(' ', array_slice(explode(' ', $sql), 0, 3));
            if ($bind !== []) {
                $lockIds[] = $bind[0];
            }

            return 1;
        });
        $conn->method('startTrans')->willReturnCallback(static function () use (&$steps): void {
            $steps[] = 'begin';
        });
        $conn->method('select')->willReturnCallback(static function () use (&$steps, $duplicate): array {
            $steps[] = 'check';
            if (!$duplicate) {
                return [];
            }

            return [[
                'id' => 9, 'name' => '已有任务', 'status' => 1, 'handler_name' => 'tokenCleanJob',
                'handler_param' => null, 'cron_expression' => '0 0 3 * * ?', 'retry_count' => 0,
                'retry_interval' => 0, 'monitor_timeout' => 0, 'create_time' => null,
            ]];
        });
        $conn->expects(self::exactly($duplicate ? 0 : 1))->method('insert')->willReturn(9);
        $conn->expects(self::exactly($duplicate ? 0 : 1))->method('commit');
        $conn->expects(self::exactly($duplicate ? 1 : 0))->method('rollback');
        $job = $this->createStub(JobHandler::class);
        $job->method('name')->willReturn('tokenCleanJob');
        $service = new JobService($conn, new JobRepository($config), new JobHandlerRegistry([$job]), $config, new JobControlClient($config, $logger), $logger);
        try {
            $id = $service->createJob(1, new JobSaveReqVO(null, '并发创建', 'tokenCleanJob', null, '0 0 3 * * ?', 0, 0, null));
            self::assertFalse($duplicate);
            self::assertSame(9, $id);
        } catch (ServiceException $e) {
            self::assertTrue($duplicate);
            self::assertSame(1_001_001_001, $e->errorCode);
        }
        self::assertSame(['SET TRANSACTION ISOLATION', 'begin', 'INSERT INTO infra_job', 'DELETE FROM infra_job', 'check'], $steps);
        self::assertCount(2, $lockIds);
        self::assertSame($lockIds[0], $lockIds[1]);
        self::assertLessThan(0, $lockIds[0]);
    }
}
