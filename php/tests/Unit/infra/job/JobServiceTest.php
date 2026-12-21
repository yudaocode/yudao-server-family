<?php

declare(strict_types=1);

namespace tests\Unit\infra\job;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\job\JobControlClient;
use app\framework\job\JobHandlerRegistry;
use app\infra\job\JobRepository;
use app\infra\job\JobSaveReqVO;
use app\infra\job\JobService;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;
use think\db\PDOConnection;
use think\db\Query;

final class JobServiceTest extends TestCase
{
    public function testOceanBaseChecksDuplicateAfterTakingRowLock(): void
    {
        $config = YudaoConfig::fromEnv([
            'YUDAO_DATABASE_URL' => 'mysql://test:test@localhost/test',
            'YUDAO_REDIS_URL' => 'redis://localhost/0',
        ]);
        $logger = new NullLogger();
        $conn = $this->createMock(PDOConnection::class);
        $conn->method('getConfig')->willReturn('');
        $conn->method('newQuery')->willReturnCallback(static fn() => (new Query($conn))->setOption('filter', []));
        $steps = [];
        $conn->method('query')->willReturnCallback(static function (string $sql) use (&$steps): array {
            $steps[] = $sql;

            return $sql === 'SELECT VERSION() AS version' ? [['version' => '5.7.25-OceanBase_CE-v4.4.2.1']] : [['id' => 5]];
        });
        $conn->expects(self::once())->method('execute')->with('SET TRANSACTION ISOLATION LEVEL READ COMMITTED');
        $conn->method('startTrans')->willReturnCallback(static function () use (&$steps): void {
            $steps[] = 'begin';
        });
        $conn->method('find')->willReturnCallback(static function () use (&$steps): array {
            $steps[] = 'check';

            return [
                'id' => 9, 'name' => '已有任务', 'status' => 1, 'handler_name' => 'tokenCleanJob',
                'handler_param' => null, 'cron_expression' => '0 0 3 * * ?', 'retry_count' => 0,
                'retry_interval' => 0, 'monitor_timeout' => 0, 'create_time' => null,
            ];
        });
        $conn->expects(self::never())->method('insert');
        $conn->expects(self::never())->method('commit');
        $conn->expects(self::once())->method('rollback');
        $service = new JobService($conn, new JobRepository($config), new JobHandlerRegistry([]), $config, new JobControlClient($config, $logger), $logger);
        try {
            $service->createJob(1, new JobSaveReqVO(null, '并发创建', 'tokenCleanJob', null, '0 0 3 * * ?', 0, 0, null));
            self::fail('同处理器名不能重复创建');
        } catch (ServiceException $e) {
            self::assertSame(1_001_001_001, $e->errorCode);
        }
        self::assertSame(['SELECT VERSION() AS version', 'begin', 'SELECT id FROM infra_job ORDER BY id LIMIT 1 FOR UPDATE', 'check'], $steps);
    }
}
