<?php

declare(strict_types=1);

namespace tests\Integration\infra;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\job\JobExecution;
use app\framework\job\JobExecutor;
use app\framework\job\JobHandler;
use app\framework\job\JobHandlerRegistry;
use app\framework\job\JobLease;
use app\framework\redis\RedisConnection;
use app\infra\enums\JobLogStatus;
use app\infra\job\JobDefinitions;
use app\infra\job\JobLogCleanJob;
use app\infra\job\JobLogDO;
use app\infra\job\JobLogRepository;
use app\infra\job\JobLogService;
use app\infra\job\JobRepository;
use Psr\Log\NullLogger;
use tests\Integration\IntegrationTestCase;

/**
 * 执行进程里的一次执行在真库上写执行日志（JobExecutor + JobLogService）：每次尝试一行、execute_index 递增、结果与状态、
 * 重试只对 Cron 触发。处理器用本测试自己的（生产登记的处理器没有能确定性失败的），另跑一次登记的 jobLogCleanJob。
 */
final class JobExecutionTest extends IntegrationTestCase
{
    private int $jobId = 0;

    protected function setUp(): void
    {
        $this->jobId = 930_000_000 + random_int(0, 9_999_999);
    }

    protected function tearDown(): void
    {
        Db::table(self::conn(), JobLogRepository::TABLE)->where('job_id', '=', $this->jobId)->delete();
        Db::table(self::conn(), JobRepository::TABLE)->where('name', 'like', 'it-exec-%')->delete();
    }

    private function executor(JobHandler ...$handlers): JobExecutor
    {
        $config = self::make(YudaoConfig::class);

        return new JobExecutor(
            new JobHandlerRegistry(array_values($handlers)),
            self::make(JobLogService::class),
            new NullLogger(),
            static fn(): \DateTimeImmutable => $config->now(),
            static function (int $micros): void {
                usleep($micros);
            },
        );
    }

    private function handler(string $name, \Closure $execute): JobHandler
    {
        return new class ($name, $execute) implements JobHandler {
            private int $calls = 0;

            public function __construct(private readonly string $name, private readonly \Closure $execute) {}

            public function name(): string
            {
                return $this->name;
            }

            public function execute(?string $param): ?string
            {
                $this->calls++;
                $result = ($this->execute)($param, $this->calls);
                assert($result === null || is_string($result));

                return $result;
            }
        };
    }

    /**
     * @return list<JobLogDO>
     */
    private function logs(): array
    {
        $zone = self::make(YudaoConfig::class)->zone();
        $rows = Db::table(self::conn(), JobLogRepository::TABLE)->where('job_id', '=', $this->jobId)->order('id')->select()->toArray();

        return array_values(array_map(static fn(array $row): JobLogDO => JobLogDO::fromRow($row, $zone), $rows));
    }

    public function testSuccessWritesRunningThenResult(): void
    {
        $executor = $this->executor($this->handler('itOkJob', static function (?string $param): string {
            usleep(120_000);

            return '处理完成 ' . $param;
        }));

        $executor->run(new JobExecution($this->jobId, 'itOkJob', '参数', 0, 0, false));

        $logs = $this->logs();
        self::assertCount(1, $logs);
        self::assertSame([1, JobLogStatus::SUCCESS, '参数', '处理完成 参数'], [$logs[0]->executeIndex, $logs[0]->status, $logs[0]->handlerParam, $logs[0]->result]);
        self::assertSame('itOkJob', $logs[0]->handlerName);
        self::assertNotNull($logs[0]->endTime);
        self::assertGreaterThanOrEqual(100, $logs[0]->duration, '时长按毫秒');
        self::assertLessThan(3000, $logs[0]->duration);
    }

    public function testLostLeaseStopsCronRetry(): void
    {
        $handler = 'lease' . $this->jobId;
        $lease = new JobLease(RedisConnection::of(self::redis()), $handler, 'first');
        self::assertSame('ok', $lease->claim($this->jobId, null));
        $executor = $this->executor($this->handler($handler, static function () use ($lease): never {
            $lease->release();
            throw new \RuntimeException('执行时失去租约');
        }));

        $execution = new JobExecution($this->jobId, $handler, null, 3, 0, false);
        self::assertSame(1, $executor->run($execution, $lease));
        self::assertCount(1, $this->logs());
    }

    public function testCronRetriesWriteOneLogPerAttempt(): void
    {
        $executor = $this->executor($this->handler('itFlakyJob', static function (?string $param, int $call): string {
            if ($call < 3) {
                throw new \RuntimeException('失败 ' . $call, 0, new \InvalidArgumentException('根因 ' . $call));
            }

            return 'ok';
        }));

        $attempts = $executor->run(new JobExecution($this->jobId, 'itFlakyJob', null, 3, 20, false));

        self::assertSame(3, $attempts);
        $logs = $this->logs();
        self::assertSame([1, 2, 3], array_map(static fn(JobLogDO $log): int => $log->executeIndex, $logs));
        self::assertSame([JobLogStatus::FAILURE, JobLogStatus::FAILURE, JobLogStatus::SUCCESS], array_map(static fn(JobLogDO $log): int => $log->status, $logs));
        self::assertSame(['InvalidArgumentException: 根因 1', 'InvalidArgumentException: 根因 2', 'ok'], array_map(static fn(JobLogDO $log): ?string => $log->result, $logs));
        self::assertNull($logs[0]->handlerParam);
    }

    public function testManualTriggerFailureWritesOneLogAndNoRetry(): void
    {
        $executor = $this->executor($this->handler('itBadJob', static function (): string {
            throw new \RuntimeException('boom');
        }));

        // 任务配置了重试 3 次，但手动触发（JobExecution::manual）不带重试参数
        $definition = new \app\framework\job\JobDefinition($this->jobId, 'itBadJob', null, '* * * * * ?', 3, 10);
        $executor->run(JobExecution::manual($definition));

        $logs = $this->logs();
        self::assertCount(1, $logs);
        self::assertSame([1, JobLogStatus::FAILURE, 'RuntimeException: boom'], [$logs[0]->executeIndex, $logs[0]->status, $logs[0]->result]);
    }

    public function testUnregisteredHandlerWritesNoSuchBeanFailure(): void
    {
        $this->executor()->run(new JobExecution($this->jobId, 'itNoSuchJob', 'p', 0, 0, true));

        $logs = $this->logs();
        self::assertCount(1, $logs);
        self::assertSame(
            [JobLogStatus::FAILURE, "NoSuchBeanDefinitionException: No bean named 'itNoSuchJob' available"],
            [$logs[0]->status, $logs[0]->result],
        );
    }

    public function testRegisteredCleanJobRunsThroughTheExecutor(): void
    {
        $executor = $this->executor(self::make(JobLogCleanJob::class));

        $executor->run(new JobExecution($this->jobId, 'jobLogCleanJob', null, 0, 0, true));

        $logs = $this->logs();
        self::assertCount(1, $logs);
        self::assertSame(JobLogStatus::SUCCESS, $logs[0]->status);
        self::assertMatchesRegularExpression('/^定时执行清理定时任务日志数量 \d+ 个$/', (string) $logs[0]->result);
    }

    public function testJobDefinitionsReadsNotDeletedRowsWithUpdateTime(): void
    {
        $config = self::make(YudaoConfig::class);
        $name = 'it-exec-' . self::suffix();
        $now = $config->now()->format('Y-m-d H:i:s');
        $kept = Db::insert(self::conn(), JobRepository::TABLE, [
            'name' => $name . 'a', 'status' => 1, 'handler_name' => 'itDefJob', 'handler_param' => 'p', 'cron_expression' => '0 0 3 * * ?',
            'retry_count' => 2, 'retry_interval' => 300, 'monitor_timeout' => 0, 'create_time' => $now, 'update_time' => $now,
        ]);
        $paused = Db::insert(self::conn(), JobRepository::TABLE, [
            'name' => $name . 'b', 'status' => 2, 'handler_name' => 'itDefJob2', 'cron_expression' => '0 0 4 * * ?',
            'create_time' => $now, 'update_time' => $now,
        ]);
        $deleted = Db::insert(self::conn(), JobRepository::TABLE, [
            'name' => $name . 'c', 'status' => 1, 'handler_name' => 'itDefJob3', 'cron_expression' => '0 0 5 * * ?',
            'create_time' => $now, 'update_time' => $now, 'deleted' => 1,
        ]);

        $byId = [];
        foreach (self::make(JobDefinitions::class)->loadAll() as $definition) {
            $byId[$definition->id] = $definition;
        }

        self::assertArrayHasKey($kept, $byId);
        self::assertArrayHasKey($paused, $byId);
        self::assertArrayNotHasKey($deleted, $byId, '逻辑删除的行不参与调度');
        self::assertSame(['itDefJob', 'p', '0 0 3 * * ?', 2, 300, true], [
            $byId[$kept]->handlerName, $byId[$kept]->handlerParam, $byId[$kept]->cronExpression,
            $byId[$kept]->retryCount, $byId[$kept]->retryInterval, $byId[$kept]->enabled,
        ]);
        self::assertFalse($byId[$paused]->enabled);
        self::assertNull($byId[$paused]->handlerParam);
        self::assertSame($now, $byId[$kept]->updateTime?->format('Y-m-d H:i:s'), 'update_time 按配置时区读取');
        $ids = array_keys($byId);
        $sorted = $ids;
        sort($sorted);
        self::assertSame($sorted, $ids, '按编号升序');
    }
}
