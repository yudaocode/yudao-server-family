<?php

declare(strict_types=1);

namespace tests\Unit\framework\job;

use app\framework\config\YudaoConfig;
use app\framework\job\JobDefinition;
use app\framework\job\JobDefinitionSource;
use app\framework\job\JobHandlerRegistry;
use app\framework\job\JobLeaseKeeper;
use app\framework\job\JobProcessSupervisor;
use app\framework\job\JobReconciler;
use app\framework\job\JobScheduler;
use app\framework\job\JobSchedulerRuntime;
use app\framework\redis\RedisConnection;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;

/**
 * 集群认领之后的读库复核。真实 Redis 与多个调度进程由集成测试和 E2E 覆盖。
 */
final class JobSchedulerRuntimeTest extends TestCase
{
    /**
     * 读库失败时，Cron 的计划时刻已经记下，再认领只会得到 duplicate，所以跳过本次；手动触发没有这个标记，可以再试。
     */
    public function testReloadFailureSkipsCronAndRetriesManual(): void
    {
        $released = 0;
        $redis = $this->createStub(\Redis::class);
        // 认领用两个键，释放只用一个
        $redis->method('eval')->willReturnCallback(static function (string $script, array $args, int $keys) use (&$released): string|int {
            if ($keys === 2) {
                return 'ok';
            }
            $released++;

            return 1;
        });
        $logger = new NullLogger();
        $source = $this->createStub(JobDefinitionSource::class);
        $source->method('find')->willThrowException(new \RuntimeException('数据库断开'));
        $zone = new \DateTimeZone('Asia/Shanghai');
        $scheduler = new JobScheduler($zone, $logger);
        $runtime = new JobSchedulerRuntime(
            $scheduler,
            new JobReconciler($scheduler, new JobHandlerRegistry([]), $zone, $logger),
            $source,
            new JobProcessSupervisor([], __DIR__, $logger),
            YudaoConfig::fromEnv(['YUDAO_DATABASE_URL' => 'mysql://user@localhost/test', 'YUDAO_REDIS_URL' => 'redis://localhost/0']),
            $logger,
        );
        $leases = new JobLeaseKeeper(RedisConnection::of($redis), $logger);
        $claim = new \ReflectionMethod($runtime, 'claim');
        $definition = new JobDefinition(1, 'aJob', null, '0 0 3 * * ?', 0, 0);

        self::assertSame('skip', $claim->invoke($runtime, $leases, $definition, 1_000));
        self::assertSame('error', $claim->invoke($runtime, $leases, $definition, null));
        self::assertSame(2, $released, '两种情况都放掉执行锁');
        self::assertNull($leases->token('aJob'));
    }
}
