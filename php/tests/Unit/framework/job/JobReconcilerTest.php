<?php

declare(strict_types=1);

namespace tests\Unit\framework\job;

use app\framework\job\JobDefinition;
use app\framework\job\JobHandler;
use app\framework\job\JobHandlerRegistry;
use app\framework\job\JobReconciler;
use app\framework\job\JobScheduler;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;

/**
 * 对账：启动只调度已登记的开启任务，运行期间只处理变化，「同步」全量重建（含未登记的处理器）。
 */
final class JobReconcilerTest extends TestCase
{
    private \DateTimeZone $zone;

    private JobScheduler $scheduler;

    private JobReconciler $reconciler;

    protected function setUp(): void
    {
        $this->zone = new \DateTimeZone('Asia/Shanghai');
        $logger = new NullLogger();
        $this->scheduler = new JobScheduler($this->zone, $logger);
        $this->reconciler = new JobReconciler($this->scheduler, new JobHandlerRegistry([$this->handler('aJob'), $this->handler('bJob')]), $this->zone, $logger);
    }

    private function handler(string $name): JobHandler
    {
        return new class ($name) implements JobHandler {
            public function __construct(private readonly string $name) {}

            public function name(): string
            {
                return $this->name;
            }

            public function execute(?string $param): ?string
            {
                return null;
            }
        };
    }

    private function at(string $time): \DateTimeImmutable
    {
        return new \DateTimeImmutable($time, $this->zone);
    }

    private function job(int $id, string $handler = 'aJob', string $cron = '0 0 3 * * ?', bool $enabled = true, ?string $updateTime = null, int $retryCount = 0): JobDefinition
    {
        return new JobDefinition($id, $handler, null, $cron, $retryCount, 0, $enabled, $updateTime === null ? null : $this->at($updateTime));
    }

    public function testStartupSchedulesOnlyEnabledRegisteredHandlers(): void
    {
        $count = $this->reconciler->startup([
            $this->job(1, 'aJob'),
            $this->job(2, 'bJob', enabled: false),
            $this->job(3, 'ai2IndexJob'),
            $this->job(4, 'aJob', 'bad cron'),
        ], $this->at('2026-12-14 12:00:00'));

        self::assertSame(1, $count);
        self::assertSame([1], $this->scheduler->scheduledIds());
        self::assertEquals($this->at('2026-12-15 03:00:00'), $this->scheduler->nextFire(1), '启动从当前时刻起算，不补跑错过的触发');
    }

    public function testDeltaIgnoresUnchangedAndReschedulesChanged(): void
    {
        $now = $this->at('2026-12-14 12:00:00');
        $this->reconciler->startup([$this->job(1, 'aJob'), $this->job(2, 'bJob')], $now);

        // 只是更新时间变了（任务名、监控超时、直接写库刷新 update_time）：不动调度
        $this->reconciler->reconcile([$this->job(1, 'aJob', updateTime: '2026-12-14 12:00:00'), $this->job(2, 'bJob')], $this->at('2026-12-14 12:00:01'));
        self::assertEquals($this->at('2026-12-15 03:00:00'), $this->scheduler->nextFire(1));

        // Cron 改了：按新表达式重新调度；暂停：停止调度
        $this->reconciler->reconcile([
            $this->job(1, 'aJob', '0 30 4 * * ?', updateTime: '2026-12-14 12:00:05'),
            $this->job(2, 'bJob', enabled: false, updateTime: '2026-12-14 12:00:05'),
        ], $this->at('2026-12-14 12:00:06'));
        self::assertEquals($this->at('2026-12-15 04:30:00'), $this->scheduler->nextFire(1));
        self::assertSame([1], $this->scheduler->scheduledIds());

        // 恢复：按开启时刻重新起算，不补跑暂停期间错过的
        $this->reconciler->reconcile([
            $this->job(1, 'aJob', '0 30 4 * * ?', updateTime: '2026-12-14 12:00:05'),
            $this->job(2, 'bJob', updateTime: '2026-12-14 18:00:00'),
        ], $this->at('2026-12-14 18:00:01'));
        self::assertEquals($this->at('2026-12-15 03:00:00'), $this->scheduler->nextFire(2));
    }

    public function testDeltaFiresRecentOneShotImmediately(): void
    {
        $this->reconciler->startup([], $this->at('2026-12-14 12:00:00'));

        // 新建的一次性任务：写库在 12:00:34，对账在 12:00:36 才看到，唯一的触发（12:00:35）已过，调度器立即触发一次
        $this->reconciler->reconcile([$this->job(7, 'aJob', '35 0 12 14 12 ? 2026', updateTime: '2026-12-14 12:00:34')], $this->at('2026-12-14 12:00:36.500'));

        self::assertEquals($this->at('2026-12-14 12:00:35'), $this->scheduler->nextFire(7));
        self::assertCount(1, $this->scheduler->tick($this->at('2026-12-14 12:00:36.600')));
        self::assertSame([], $this->scheduler->scheduledIds(), '之后没有触发');
    }

    public function testDeltaSkipsUnregisteredHandlerButDoesNotUndoSync(): void
    {
        $rows = [$this->job(1, 'aJob'), $this->job(3, 'ai2IndexJob', '*/5 * * * * ?')];
        $this->reconciler->startup($rows, $this->at('2026-12-14 12:00:00'));
        self::assertSame([1], $this->scheduler->scheduledIds());

        // 「同步」：处理器未登记的开启任务也调度（到点由执行进程写失败日志）
        self::assertSame(2, $this->reconciler->sync($rows, $this->at('2026-12-14 12:00:01')));
        self::assertSame([1, 3], $this->scheduler->scheduledIds());

        // 之后的对账摘要没变，不撤掉「同步」调度的未登记任务
        $this->reconciler->reconcile($rows, $this->at('2026-12-14 12:00:02'));
        $ids = $this->scheduler->scheduledIds();
        self::assertSame([1, 3], $ids);

        // 改动后的未登记任务按对账规则不调度
        $this->reconciler->reconcile([$this->job(1, 'aJob'), $this->job(3, 'ai2IndexJob', '*/10 * * * * ?', updateTime: '2026-12-14 12:00:03')], $this->at('2026-12-14 12:00:03.500'));
        self::assertSame([1], $this->scheduler->scheduledIds());
    }

    public function testDeletedRowsLeaveTheScheduleAndCancelQueuedTriggers(): void
    {
        $this->reconciler->startup([$this->job(1, 'aJob'), $this->job(2, 'bJob')], $this->at('2026-12-14 12:00:00'));
        $this->scheduler->trigger($this->job(9, 'bJob'));
        self::assertSame([1, 2, 9], $this->scheduler->knownIds());

        // 库里只剩任务 1：任务 2 停止调度，已经不在库里的任务 9 排队中的手动触发取消
        $this->reconciler->reconcile([$this->job(1, 'aJob')], $this->at('2026-12-14 12:00:01'));

        self::assertSame([1], $this->scheduler->knownIds());
    }

    public function testSyncRebuildsFromNowAndStopsPaused(): void
    {
        $this->reconciler->startup([$this->job(1, 'aJob'), $this->job(2, 'bJob')], $this->at('2026-12-14 12:00:00'));

        $count = $this->reconciler->sync([$this->job(1, 'aJob', '0 0 5 * * ?'), $this->job(2, 'bJob', enabled: false)], $this->at('2026-12-14 12:00:10'));

        self::assertSame(1, $count);
        self::assertEquals($this->at('2026-12-15 05:00:00'), $this->scheduler->nextFire(1));
        self::assertSame([1], $this->scheduler->scheduledIds());
    }

    public function testExpressionThatNeverFiresIsNotScheduled(): void
    {
        $this->reconciler->startup([$this->job(1, 'aJob', '0 0 12 14 12 ? 2020')], $this->at('2026-12-14 12:00:00'));

        self::assertSame([], $this->scheduler->scheduledIds());
    }
}
