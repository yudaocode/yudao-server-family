<?php

declare(strict_types=1);

namespace tests\Unit\framework\job;

use app\framework\job\JobExecution;
use app\framework\job\JobExecutor;
use app\framework\job\JobHandler;
use app\framework\job\JobHandlerRegistry;
use app\framework\job\JobLease;
use app\framework\job\JobLogRecorder;
use app\framework\redis\RedisConnection;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;

/**
 * 执行进程里的一次执行：每次尝试一条日志、重试只对 Cron 触发、失败结果取根因文本（Java JobHandlerInvoker）。
 */
final class JobExecutorTest extends TestCase
{
    /** @var list<list<mixed>> */
    private array $events = [];

    private \DateTimeImmutable $clock;

    /** @var list<int> */
    private array $sleeps = [];

    protected function setUp(): void
    {
        $this->events = [];
        $this->sleeps = [];
        $this->clock = new \DateTimeImmutable('2026-12-14 12:00:00.000', new \DateTimeZone('Asia/Shanghai'));
    }

    /**
     * @param \Closure(?string, int): ?string $execute
     */
    private function executor(\Closure $execute, ?JobLogRecorder $logs = null, string $name = 'aJob'): JobExecutor
    {
        $handler = new class ($name, $execute) implements JobHandler {
            private int $calls = 0;

            /** @param \Closure(?string, int): ?string $execute */
            public function __construct(private readonly string $name, private readonly \Closure $execute) {}

            public function name(): string
            {
                return $this->name;
            }

            public function execute(?string $param): ?string
            {
                $this->calls++;

                return ($this->execute)($param, $this->calls);
            }
        };

        return new JobExecutor(
            new JobHandlerRegistry([$handler]),
            $logs ?? $this->recorder(),
            new NullLogger(),
            function (): \DateTimeImmutable {
                $this->clock = $this->clock->modify('+250 milliseconds');

                return $this->clock;
            },
            function (int $micros): void {
                $this->sleeps[] = $micros;
            },
        );
    }

    private function recorder(bool $failCreate = false, bool $failUpdate = false): JobLogRecorder
    {
        $events = &$this->events;

        return new class ($events, $failCreate, $failUpdate) implements JobLogRecorder {
            private int $nextId = 100;

            /** @param list<list<mixed>> $events */
            public function __construct(private array &$events, private readonly bool $failCreate, private readonly bool $failUpdate) {}

            public function createJobLog(int $jobId, \DateTimeInterface $beginTime, string $handlerName, ?string $handlerParam, int $executeIndex): int
            {
                if ($this->failCreate) {
                    throw new \RuntimeException('db down');
                }
                $this->events[] = ['create', $jobId, $handlerName, $handlerParam, $executeIndex];

                return $this->nextId++;
            }

            public function updateJobLogResult(int $logId, \DateTimeInterface $endTime, int $duration, bool $success, ?string $result): void
            {
                if ($this->failUpdate) {
                    throw new \RuntimeException('result too long');
                }
                $this->events[] = ['update', $logId, $duration, $success, $result];
            }
        };
    }

    public function testSuccessWritesOneLogWithHandlerResult(): void
    {
        $executor = $this->executor(static fn(?string $param): string => 'done ' . $param);

        $attempts = $executor->run(new JobExecution(5, 'aJob', 'x', 3, 100, false));

        self::assertSame(1, $attempts);
        self::assertSame([['create', 5, 'aJob', 'x', 1], ['update', 100, 250, true, 'done x']], $this->events);
        self::assertSame([], $this->sleeps);
    }

    public function testNullResultIsNotWritten(): void
    {
        $this->executor(static fn(): ?string => null)->run(new JobExecution(5, 'aJob', null, 0, 0, false));

        self::assertSame([['create', 5, 'aJob', null, 1], ['update', 100, 250, true, null]], $this->events);
    }

    public function testCronRetriesWithIncreasingExecuteIndexUntilSuccess(): void
    {
        $executor = $this->executor(static function (?string $param, int $call): string {
            if ($call < 3) {
                throw new \RuntimeException('boom ' . $call);
            }

            return 'ok';
        });

        $attempts = $executor->run(new JobExecution(5, 'aJob', null, 3, 120, false));

        self::assertSame(3, $attempts);
        self::assertSame([
            ['create', 5, 'aJob', null, 1], ['update', 100, 250, false, 'RuntimeException: boom 1'],
            ['create', 5, 'aJob', null, 2], ['update', 101, 250, false, 'RuntimeException: boom 2'],
            ['create', 5, 'aJob', null, 3], ['update', 102, 250, true, 'ok'],
        ], $this->events);
        self::assertSame(120_000, array_sum($this->sleeps) / 2, '每次失败后等 retryInterval 毫秒，共两次');
    }

    public function testRetryStopsAtRetryCountAndLastFailureIsRecorded(): void
    {
        $executor = $this->executor(static function (): string {
            throw new \LogicException('always');
        });

        $attempts = $executor->run(new JobExecution(5, 'aJob', null, 2, 0, false));

        self::assertSame(3, $attempts, '重试 2 次共 3 次尝试，execute_index 1 至 3');
        self::assertSame([1, 2, 3], array_values(array_map(static fn(array $e): int => (int) $e[4], array_filter($this->events, static fn(array $e): bool => $e[0] === 'create'))));
        self::assertSame([], $this->sleeps, '重试间隔 0 不等待');
    }

    public function testManualTriggerNeverRetries(): void
    {
        $executor = $this->executor(static function (): string {
            throw new \RuntimeException('boom');
        });

        // 手动触发的执行描述不带重试参数（JobExecution::manual），即使任务配置了重试
        $attempts = $executor->run(new JobExecution(5, 'aJob', null, 0, 0, true));

        self::assertSame(1, $attempts);
        self::assertCount(2, $this->events);
    }

    public function testFailureResultIsRootCauseMessage(): void
    {
        $executor = $this->executor(static function (): string {
            throw new \RuntimeException('outer', 0, new \InvalidArgumentException('inner', 0, new \DomainException('root cause')));
        });

        $executor->run(new JobExecution(5, 'aJob', null, 0, 0, false));

        self::assertSame(['update', 100, 250, false, 'DomainException: root cause'], $this->events[1]);
    }

    public function testErrorsAreCaughtToo(): void
    {
        $executor = $this->executor(static function (): string {
            throw new \TypeError('bad type');
        });

        $executor->run(new JobExecution(5, 'aJob', null, 0, 0, false));

        self::assertSame(['update', 100, 250, false, 'TypeError: bad type'], $this->events[1]);
    }

    public function testUnregisteredHandlerWritesNoSuchBeanFailure(): void
    {
        $executor = $this->executor(static fn(): ?string => null);

        $attempts = $executor->run(new JobExecution(5, 'missingJob', 'p', 0, 0, true));

        self::assertSame(1, $attempts);
        self::assertSame([
            ['create', 5, 'missingJob', 'p', 1],
            ['update', 100, 250, false, "NoSuchBeanDefinitionException: No bean named 'missingJob' available"],
        ], $this->events);
    }

    public function testCreateLogFailureSkipsTheHandlerAndWritesNoResult(): void
    {
        $called = false;
        $executor = $this->executor(static function () use (&$called): string {
            $called = true;

            return 'x';
        }, $this->recorder(failCreate: true));

        $attempts = $executor->run(new JobExecution(5, 'aJob', null, 0, 0, false));

        self::assertSame(1, $attempts);
        self::assertFalse($called, '写日志失败时不运行处理器（Java 的 createJobLog 在同一个 try 里）');
        self::assertSame([], $this->events);
    }

    public function testUpdateFailureIsSwallowed(): void
    {
        $executor = $this->executor(static fn(): string => 'ok', $this->recorder(failUpdate: true));

        self::assertSame(1, $executor->run(new JobExecution(5, 'aJob', null, 0, 0, false)));
        self::assertSame([['create', 5, 'aJob', null, 1]], $this->events, '结果写回失败只记应用日志，日志停在运行中（同 Java）');
    }

    public function testStandbyBeforeStartDoesNothing(): void
    {
        $executor = $this->executor(static fn(): string => 'ok');
        $executor->requestStandby();

        self::assertSame(0, $executor->run(new JobExecution(5, 'aJob', null, 0, 0, false)));
        self::assertSame([], $this->events);
    }

    public function testStandbyEndsRetryWaitAndStopsFurtherAttempts(): void
    {
        $executor = null;
        $executor = $this->executor(static function () use (&$executor): string {
            assert($executor instanceof JobExecutor);
            $executor->requestStandby(); // 第一次执行期间调度进程开始停止
            throw new \RuntimeException('boom');
        });

        $attempts = $executor->run(new JobExecution(5, 'aJob', null, 5, 60_000, false));

        self::assertSame(1, $attempts, '收到 SIGUSR1 后不再开始新的尝试，重试等待立即结束');
        self::assertSame([], $this->sleeps);
    }

    public function testTerminateInterruptsRunningHandlerAndRecordsFailure(): void
    {
        $executor = null;
        $executor = $this->executor(static function () use (&$executor): string {
            assert($executor instanceof JobExecutor);
            $executor->requestTerminate(); // 模拟信号处理函数在处理器运行期间抛出 JobTerminatedException

            return 'unreachable';
        });

        $attempts = $executor->run(new JobExecution(5, 'aJob', null, 3, 0, false));

        self::assertSame(1, $attempts);
        self::assertSame(['update', 100, 250, false, 'JobTerminatedException: 执行进程收到终止信号，处理器被中断'], $this->events[1]);
    }

    public function testHandlerSwallowingTerminationIsStillRecordedAsFailure(): void
    {
        $executor = null;
        $executor = $this->executor(static function () use (&$executor): string {
            assert($executor instanceof JobExecutor);
            try {
                $executor->requestTerminate();
            } catch (\Throwable) {
                // 处理器按普通异常吞掉终止（评审 R1-GLM-01 的 DemoJob 写法）
            }

            return 'swallowed';
        });

        $attempts = $executor->run(new JobExecution(5, 'aJob', null, 3, 0, false));

        self::assertSame(1, $attempts, '终止后不重试');
        self::assertSame(['update', 100, 250, false, 'JobTerminatedException: 执行进程收到终止信号，处理器被中断'], $this->events[1]);
    }

    /** Redis 故障时不能当作仍持锁：恢复后再执行，一直不能确认就不执行。 */
    public function testLeaseMustBeConfirmedBeforeEachAttempt(): void
    {
        $down = new \RedisException('连接断开');
        foreach ([[[$down, $down, 1], 1, 2], [[$down, $down, $down, $down, $down], 0, 4], [[$down, 0], 0, 1]] as [$replies, $attempts, $waits]) {
            $this->events = [];
            $this->sleeps = [];
            $redis = $this->createStub(\Redis::class);
            $redis->method('eval')->willReturnCallback(static function () use (&$replies): int {
                $reply = array_shift($replies);
                if ($reply instanceof \Throwable) {
                    throw $reply;
                }

                return (int) $reply;
            });
            $executor = $this->executor(static fn(): string => 'ok');

            self::assertSame($attempts, $executor->run(new JobExecution(5, 'aJob', null, 0, 0, false), new JobLease(RedisConnection::of($redis), 'aJob', 't')));
            self::assertCount($attempts * 2, $this->events);
            self::assertSame($waits * 1_000_000, array_sum($this->sleeps));
        }
    }

    public function testTerminateOutsideHandlerDoesNotThrow(): void
    {
        $executor = $this->executor(static fn(): string => 'ok');

        $executor->requestTerminate();

        self::assertSame(0, $executor->run(new JobExecution(5, 'aJob', null, 0, 0, false)));
    }
}
