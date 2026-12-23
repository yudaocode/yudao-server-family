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
    private int $released = 0;

    private JobLeaseKeeper $leases;

    protected function setUp(): void
    {
        $redis = $this->createStub(\Redis::class);
        // 认领用两个键，释放只用一个
        $redis->method('eval')->willReturnCallback(function (string $script, array $args, int $keys): string|int {
            if ($keys === 2) {
                return 'ok';
            }
            $this->released++;

            return 1;
        });
        $this->leases = new JobLeaseKeeper(RedisConnection::of($redis), new NullLogger());
    }

    /**
     * 读库失败时，Cron 的计划时刻已经记下，再认领只会得到 duplicate，所以跳过本次；手动触发没有这个标记，可以再试。
     */
    public function testReloadFailureSkipsCronAndRetriesManual(): void
    {
        $source = $this->createStub(JobDefinitionSource::class);
        $source->method('find')->willThrowException(new \RuntimeException('数据库断开'));
        $definition = new JobDefinition(1, 'aJob', null, '0 0 3 * * ?', 0, 0);

        self::assertSame('skip', $this->claim($source, $definition, 1_000));
        self::assertSame('error', $this->claim($source, $definition, null));
        self::assertSame(2, $this->released, '两种情况都放掉执行锁');
        self::assertNull($this->leases->token('aJob'));
    }

    /**
     * 本机还按旧定义认领了 03:00，此时库里的任务已经改过：新定义这一刻也触发时按新定义执行，否则跳过。
     */
    public function testChangedDefinition(): void
    {
        $planned = new \DateTimeImmutable('2026-01-05 03:00:00', new \DateTimeZone('Asia/Shanghai'))->getTimestamp();
        $old = new JobDefinition(1, 'aJob', 'old', '0 0 3 * * ?', 0, 0);
        foreach ([
            '只改参数' => [new JobDefinition(1, 'aJob', 'new', '0 0 3 * * ?', 2, 100), true],
            '新表达式同刻触发' => [new JobDefinition(1, 'aJob', 'new', '0 0/30 * * * ?', 2, 100), true],
            '新表达式只在这一刻触发' => [new JobDefinition(1, 'aJob', 'new', '0 0 3 5 1 ? 2026', 2, 100), true],
            '新表达式晚一秒' => [new JobDefinition(1, 'aJob', 'new', '1 0 3 * * ?', 2, 100), false],
            '新表达式已经没有触发时间' => [new JobDefinition(1, 'aJob', 'new', '0 0 3 5 1 ? 2025', 2, 100), false],
            '新表达式不正确' => [new JobDefinition(1, 'aJob', 'new', 'x', 2, 100), false],
            '新表达式同刻触发但已暂停' => [new JobDefinition(1, 'aJob', 'new', '0 0/30 * * * ?', 2, 100, false), false],
            '换了处理器' => [new JobDefinition(1, 'bJob', 'new', '0 0 3 * * ?', 2, 100), false],
            '已删除' => [null, false],
        ] as $case => [$current, $run]) {
            $source = $this->createStub(JobDefinitionSource::class);
            $source->method('find')->willReturn($current);
            $this->released = 0;
            self::assertSame($run ? $current : 'skip', $this->claim($source, $old, $planned), $case);
            self::assertSame($run ? 0 : 1, $this->released, $case);
        }
    }

    /** 手动触发用提交时的参数，暂停或改过表达式也执行（Java 把参数放进触发器）。 */
    public function testManualKeepsSubmittedDefinition(): void
    {
        $source = $this->createStub(JobDefinitionSource::class);
        $source->method('find')->willReturn(new JobDefinition(1, 'aJob', 'new', '0 0 4 * * ?', 2, 100, false));
        $submitted = new JobDefinition(1, 'aJob', 'old', '', 0, 0);

        self::assertSame($submitted, $this->claim($source, $submitted, null));
    }

    private function claim(JobDefinitionSource $source, JobDefinition $definition, ?int $planned): mixed
    {
        $logger = new NullLogger();
        $zone = new \DateTimeZone('Asia/Shanghai');
        $scheduler = new JobScheduler($zone, $logger);
        $runtime = new JobSchedulerRuntime(
            $scheduler,
            new JobReconciler($scheduler, new JobHandlerRegistry([]), $zone, $logger),
            $source,
            new JobProcessSupervisor([], __DIR__, $logger),
            YudaoConfig::fromEnv([
                'YUDAO_DATABASE_URL' => 'mysql://user@localhost/test', 'YUDAO_REDIS_URL' => 'redis://localhost/0', 'YUDAO_TIME_ZONE' => 'Asia/Shanghai',
            ]),
            $logger,
        );

        return new \ReflectionMethod($runtime, 'claim')->invoke($runtime, $this->leases, $definition, $planned);
    }
}
