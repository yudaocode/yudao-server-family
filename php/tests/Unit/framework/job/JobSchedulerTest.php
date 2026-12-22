<?php

declare(strict_types=1);

namespace tests\Unit\framework\job;

use app\framework\job\JobDefinition;
use app\framework\job\JobExecution;
use app\framework\job\JobScheduler;
use app\framework\job\quartz\CronExpression;
use PHPUnit\Framework\TestCase;
use Psr\Log\AbstractLogger;

/**
 * 调度器的到点、跳过、排队、推进决策（不开进程、不读时钟）：规则同 Go `framework/job.Scheduler`（go/AGENTS.md 第 9 节）。
 */
final class JobSchedulerTest extends TestCase
{
    private \DateTimeZone $zone;

    /** @var list<string> */
    private array $logs = [];

    private JobScheduler $scheduler;

    protected function setUp(): void
    {
        $this->zone = new \DateTimeZone('Asia/Shanghai');
        $this->logs = [];
        $logs = &$this->logs;
        $this->scheduler = new JobScheduler($this->zone, new class ($logs) extends AbstractLogger {
            /** @param list<string> $logs */
            public function __construct(private array &$logs) {}

            public function log($level, string|\Stringable $message, array $context = []): void
            {
                $this->logs[] = (string) $message;
            }
        });
    }

    private function at(string $time): \DateTimeImmutable
    {
        return new \DateTimeImmutable($time, $this->zone);
    }

    private function definition(int $id, string $handler = 'aJob', string $cron = '* * * * * ?', int $retryCount = 0, int $retryInterval = 0): JobDefinition
    {
        return new JobDefinition($id, $handler, 'p' . $id, $cron, $retryCount, $retryInterval);
    }

    private function schedule(JobDefinition $definition, string $first): void
    {
        $this->scheduler->schedule($definition, CronExpression::parse($definition->cronExpression), $this->at($first));
    }

    public function testBusyClusterLockKeepsManualRequestAndConsumesCronFire(): void
    {
        $now = $this->at('2026-12-14 12:00:01');
        $definition = $this->definition(1);
        $this->schedule($definition, '2026-12-14 12:00:01');
        $this->scheduler->trigger($definition);
        $times = [];
        $busy = static function (JobDefinition $job, ?int $planned) use (&$times): string {
            $times[] = $planned;

            return 'busy';
        };

        self::assertSame([], $this->scheduler->tick($now, $busy));
        self::assertSame([null, $now->getTimestamp()], $times);
        self::assertEquals($now->modify('+1 second'), $this->scheduler->nextFire(1));
        self::assertSame([], $this->scheduler->tick($now->modify('+900 milliseconds'), $busy));
        self::assertCount(2, $times, '执行锁被占用时每秒再试一次，不逐个时钟周期访问 Redis');
        self::assertEquals([JobExecution::manual($definition)], $this->scheduler->tick($now->modify('+1 second'), $this->claimed(...)));
    }

    public function testManualTriggerSurvivesShortOutageAndIsDroppedAfterLimit(): void
    {
        $now = $this->at('2026-12-14 12:00:00');
        $definition = $this->definition(1);
        $error = static fn(): string => 'error';
        $this->scheduler->trigger($definition);
        self::assertSame([], $this->scheduler->tick($now, $error));
        self::assertSame([], $this->scheduler->tick($now->modify('+29 seconds'), $error));
        self::assertEquals([JobExecution::manual($definition)], $this->scheduler->tick($now->modify('+30 seconds'), $this->claimed(...)));

        $this->scheduler->finished('aJob');
        $this->scheduler->trigger($definition);
        self::assertSame([], $this->scheduler->tick($now, $error));
        self::assertSame([], $this->scheduler->tick($now->modify('+30 seconds'), $error));
        self::assertSame([], $this->scheduler->tick($now->modify('+40 seconds'), $this->claimed(...)));
        self::assertContains('手动触发一直无法认领，已放弃', $this->logs);
    }

    /** 本机时钟比 Redis 快 3 秒：等到 Redis 时钟走到计划时刻，后面每一秒的触发也不丢。 */
    public function testWaitsForRedisClockWithoutLosingFires(): void
    {
        $now = $this->at('2026-12-14 12:00:01');
        $this->schedule($this->definition(1), '2026-12-14 12:00:01');
        $fired = [];
        for ($millis = 0; $millis < 6000; $millis += 100) {
            $local = $now->modify("+{$millis} milliseconds");
            $redis = $local->getTimestamp() - 3;
            $claim = static function (JobDefinition $job, ?int $planned) use ($redis, $now, &$fired): string|JobDefinition {
                if ($planned > $redis) {
                    return 'early';
                }
                $fired[] = $planned - $now->getTimestamp();

                return $job;
            };
            foreach ($this->scheduler->tick($local, $claim) as $execution) {
                $this->scheduler->finished($execution->handlerName);
            }
        }
        self::assertSame([0, 1, 2], $fired);
    }

    /** 尚早与故障只在认领窗口内再试，之后跳过本次，从当前时刻往后算。 */
    public function testEarlyAndErrorStopAtFireWindow(): void
    {
        $now = $this->at('2026-12-14 12:00:01');
        foreach (['early' => 51, 'error' => 6] as $status => $expected) {
            $this->logs = [];
            $this->schedule($this->definition(1), '2026-12-14 12:00:01');
            $calls = 0;
            $claim = static function (JobDefinition $job, ?int $planned) use (&$calls, $status, $now): string {
                self::assertSame($now->getTimestamp(), $planned);
                $calls++;

                return $status;
            };
            for ($millis = 0; $millis <= 5000; $millis += 100) {
                self::assertSame([], $this->scheduler->tick($now->modify("+{$millis} milliseconds"), $claim));
            }
            self::assertSame($expected, $calls, $status);
            self::assertEquals($now->modify('+6 seconds'), $this->scheduler->nextFire(1));
            self::assertContains('定时任务未能在认领窗口内触发，跳过本次', $this->logs);
        }
    }

    public function testClaimedDefinitionIsExecuted(): void
    {
        $now = $this->at('2026-12-14 12:00:01');
        $this->schedule($this->definition(1), '2026-12-14 12:00:01');
        $current = new JobDefinition(1, 'aJob', '新参数', '* * * * * ?', 2, 30);

        self::assertEquals([JobExecution::cron($current)], $this->scheduler->tick($now, static fn(): JobDefinition => $current));
    }

    private function claimed(JobDefinition $definition): JobDefinition
    {
        return $definition;
    }

    public function testOtherStatusesConsumeTheFire(): void
    {
        $now = $this->at('2026-12-14 12:00:01');
        foreach (['expired' => 1, 'busy' => 1, 'duplicate' => 1, 'skip' => 1] as $status => $expected) {
            $this->schedule($this->definition(1), '2026-12-14 12:00:01');
            $calls = 0;
            $claim = static function () use (&$calls, $status): string {
                $calls++;

                return $status;
            };
            foreach ([0, 100, 200] as $millis) {
                self::assertSame([], $this->scheduler->tick($now->modify("+{$millis} milliseconds"), $claim));
            }
            self::assertSame($expected, $calls, $status);
            self::assertEquals($now->modify('+1 second'), $this->scheduler->nextFire(1));
        }
    }

    public function testCronFiresWhenDueAndAdvances(): void
    {
        $this->schedule($this->definition(1, 'aJob', '* * * * * ?', 2, 500), '2026-12-14 12:00:01');

        self::assertSame([], $this->scheduler->tick($this->at('2026-12-14 12:00:00.900')));
        $starts = $this->scheduler->tick($this->at('2026-12-14 12:00:01.050'));

        self::assertEquals([new JobExecution(1, 'aJob', 'p1', 2, 500, false)], $starts, 'Cron 触发带任务的重试参数');
        self::assertEquals($this->at('2026-12-14 12:00:02'), $this->scheduler->nextFire(1));
    }

    public function testTickExactlyAtFireTimeAdvancesOnlyDueJobs(): void
    {
        $this->schedule($this->definition(1), '2026-12-14 12:00:01');
        $this->schedule($this->definition(2, 'bJob'), '2026-12-14 12:00:05');
        $now = $this->at('2026-12-14 12:00:01');

        self::assertEquals([new JobExecution(1, 'aJob', 'p1', 0, 0, false)], $this->scheduler->tick($now));
        self::assertEquals($this->at('2026-12-14 12:00:02'), $this->scheduler->nextFire(1));
        self::assertEquals($this->at('2026-12-14 12:00:05'), $this->scheduler->nextFire(2));
    }

    public function testFirstFireInThePastFiresOnceImmediately(): void
    {
        // 第一次触发已过（写库与对账之间过去了）：到点判断立即触发一次，之后从当前时刻起算
        $this->schedule($this->definition(1, 'aJob', '0 0 12 * * ?'), '2026-12-14 11:59:59');

        self::assertCount(1, $this->scheduler->tick($this->at('2026-12-14 12:00:00.300')));
        self::assertEquals($this->at('2026-12-15 12:00:00'), $this->scheduler->nextFire(1));
    }

    public function testSkipWhenSameHandlerStillRunning(): void
    {
        $this->schedule($this->definition(1), '2026-12-14 12:00:01');

        self::assertCount(1, $this->scheduler->tick($this->at('2026-12-14 12:00:01.050')));
        self::assertTrue($this->scheduler->isRunning('aJob'));
        // 处理器仍在执行（含重试）：本次触发跳过，但计时照常推进
        self::assertSame([], $this->scheduler->tick($this->at('2026-12-14 12:00:02.050')));
        self::assertEquals($this->at('2026-12-14 12:00:03'), $this->scheduler->nextFire(1));
        self::assertContains('定时任务的处理器仍在执行，跳过本次触发', $this->logs);

        $this->scheduler->finished('aJob');
        self::assertCount(1, $this->scheduler->tick($this->at('2026-12-14 12:00:03.050')));
    }

    public function testNoCatchUpAfterStall(): void
    {
        $this->schedule($this->definition(1), '2026-12-14 12:00:01');

        // 进程卡了 9 秒：只触发一次，下一次从当前时刻起算，不补跑错过的
        self::assertCount(1, $this->scheduler->tick($this->at('2026-12-14 12:00:10.200')));
        self::assertEquals($this->at('2026-12-14 12:00:11'), $this->scheduler->nextFire(1));
    }

    public function testSameHandlerOfTwoJobsRunsOnlyOneAtATime(): void
    {
        $this->schedule($this->definition(1, 'aJob'), '2026-12-14 12:00:01');
        $this->schedule($this->definition(2, 'aJob'), '2026-12-14 12:00:01');
        $this->schedule($this->definition(3, 'bJob'), '2026-12-14 12:00:01');

        $starts = $this->scheduler->tick($this->at('2026-12-14 12:00:01.050'));

        self::assertSame([1, 3], array_map(static fn(JobExecution $e): int => $e->jobId, $starts), '编号小的先占处理器，另一个跳过');
    }

    public function testManualTriggersQueueInOrderAndWaitForTheHandler(): void
    {
        $this->schedule($this->definition(1), '2026-12-14 12:00:01');
        self::assertCount(1, $this->scheduler->tick($this->at('2026-12-14 12:00:01.050')));

        self::assertTrue($this->scheduler->trigger($this->definition(10, 'aJob', '', 3, 100)));
        self::assertTrue($this->scheduler->trigger($this->definition(11, 'aJob')));
        self::assertSame([], $this->scheduler->tick($this->at('2026-12-14 12:00:01.100')), '处理器占用中，手动触发排队');

        $this->scheduler->finished('aJob');
        $first = $this->scheduler->tick($this->at('2026-12-14 12:00:01.150'));
        self::assertEquals([new JobExecution(10, 'aJob', 'p10', 0, 0, true)], $first, '手动触发不重试');
        self::assertSame([], $this->scheduler->tick($this->at('2026-12-14 12:00:01.200')), '第一个还没结束，第二个继续等');

        $this->scheduler->finished('aJob');
        self::assertEquals([new JobExecution(11, 'aJob', 'p11', 0, 0, true)], $this->scheduler->tick($this->at('2026-12-14 12:00:01.250')));
    }

    public function testManualGoesBeforeDueCronAndCronIsSkipped(): void
    {
        $this->schedule($this->definition(1), '2026-12-14 12:00:01');
        $this->scheduler->trigger($this->definition(10, 'aJob'));

        $starts = $this->scheduler->tick($this->at('2026-12-14 12:00:01.050'));

        self::assertEquals([new JobExecution(10, 'aJob', 'p10', 0, 0, true)], $starts);
    }

    public function testManualDoesNotAdvanceCronWatermark(): void
    {
        $this->schedule($this->definition(1, 'aJob', '0 0 3 * * ?'), '2026-12-15 03:00:00');
        $this->scheduler->trigger($this->definition(1, 'aJob', '0 0 3 * * ?'));

        self::assertCount(1, $this->scheduler->tick($this->at('2026-12-14 12:00:00')));
        self::assertEquals($this->at('2026-12-15 03:00:00'), $this->scheduler->nextFire(1));
    }

    public function testRemoveCancelsQueuedTriggersButUnscheduleDoesNot(): void
    {
        $this->schedule($this->definition(1, 'aJob'), '2026-12-14 12:00:01');
        $this->scheduler->tick($this->at('2026-12-14 12:00:01.050'));
        $this->scheduler->trigger($this->definition(10, 'aJob'));
        $this->scheduler->trigger($this->definition(10, 'aJob'));
        $this->scheduler->trigger($this->definition(11, 'aJob'));
        self::assertSame([1, 10, 11], $this->scheduler->knownIds());

        $this->scheduler->unschedule(10); // 暂停不取消排队
        self::assertSame([1, 10, 11], $this->scheduler->knownIds());
        $this->scheduler->remove(10); // 删除取消 10 排队中的触发
        self::assertSame([1, 11], $this->scheduler->knownIds());

        $this->scheduler->finished('aJob');
        $starts = $this->scheduler->tick($this->at('2026-12-14 12:00:02.050'));
        self::assertSame([11], array_map(static fn(JobExecution $e): int => $e->jobId, $starts));
    }

    public function testExhaustedCronLeavesTheSchedule(): void
    {
        $this->schedule($this->definition(1, 'aJob', '0 0 12 14 12 ? 2026'), '2026-12-14 12:00:00');

        self::assertCount(1, $this->scheduler->tick($this->at('2026-12-14 12:00:00.100')));
        self::assertSame([], $this->scheduler->scheduledIds(), '一次性表达式触发后没有下一次，移出调度');
        self::assertContains('定时任务没有下一次触发时间，停止调度', $this->logs);
    }

    public function testRescheduleReplacesTheEntry(): void
    {
        $this->schedule($this->definition(1, 'aJob', '0 0 3 * * ?'), '2026-12-15 03:00:00');
        $this->schedule($this->definition(1, 'bJob', '* * * * * ?', 1, 10), '2026-12-14 12:00:01');

        $starts = $this->scheduler->tick($this->at('2026-12-14 12:00:01.050'));

        self::assertEquals([new JobExecution(1, 'bJob', 'p1', 1, 10, false)], $starts);
        self::assertSame([1], $this->scheduler->scheduledIds());
    }

    public function testStandbyStopsEverything(): void
    {
        $this->schedule($this->definition(1, 'aJob'), '2026-12-14 12:00:01');
        $this->scheduler->trigger($this->definition(10, 'aJob'));

        $this->scheduler->standby();

        self::assertTrue($this->scheduler->isStandby());
        self::assertSame([], $this->scheduler->tick($this->at('2026-12-14 12:00:05')));
        self::assertFalse($this->scheduler->trigger($this->definition(11, 'aJob')));
        self::assertFalse($this->scheduler->schedule($this->definition(2), CronExpression::parse('* * * * * ?'), $this->at('2026-12-14 12:00:06')));
        self::assertSame([], $this->scheduler->knownIds());
    }

    public function testTickOnEmptySchedulerIsQuiet(): void
    {
        self::assertSame([], $this->scheduler->tick($this->at('2026-12-14 12:00:00')));
        self::assertNull($this->scheduler->nextFire(99));
    }
}
