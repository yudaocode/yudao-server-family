<?php

declare(strict_types=1);

namespace tests\Unit\framework\job;

use app\framework\job\FirstFire;
use app\framework\job\quartz\CronExpression;
use PHPUnit\Framework\TestCase;

/**
 * 对账时第一次触发的计算规则（php/AGENTS.md 第 9 节「调度」）。
 */
final class FirstFireTest extends TestCase
{
    private \DateTimeZone $zone;

    protected function setUp(): void
    {
        $this->zone = new \DateTimeZone('Asia/Shanghai');
    }

    private function at(string $time): \DateTimeImmutable
    {
        return new \DateTimeImmutable($time, $this->zone);
    }

    public function testAfterNowIsStrictlyAfterNow(): void
    {
        $cron = CronExpression::parse('0 0 3 * * ?');

        self::assertEquals($this->at('2026-12-15 03:00:00'), FirstFire::afterNow($cron, $this->at('2026-12-14 12:00:00'), $this->zone));
        self::assertEquals($this->at('2026-12-16 03:00:00'), FirstFire::afterNow($cron, $this->at('2026-12-15 03:00:00'), $this->zone));
    }

    public function testRecentWriteIncludesTheSecondOfTheWrite(): void
    {
        // 写库当秒（update_time 按秒截断）的触发也算：Quartz CronTrigger 的第一次触发是 startTime - 1 秒之后的下一次
        $cron = CronExpression::parse('* * * * * ?');

        $first = FirstFire::afterChange($cron, $this->at('2026-12-14 12:00:05'), $this->at('2026-12-14 12:00:05.900'), $this->zone);

        self::assertEquals($this->at('2026-12-14 12:00:05'), $first);
    }

    public function testOneShotWhoseTimePassedBetweenWriteAndReconcileIsKept(): void
    {
        // 一次性表达式（到秒、指定年份）的触发就在写库后一秒：对账晚了 2 秒才看到，第一次触发已过，仍返回它（调度器立即触发一次）
        $cron = CronExpression::parse('35 0 12 14 12 ? 2026');

        $first = FirstFire::afterChange($cron, $this->at('2026-12-14 12:00:34'), $this->at('2026-12-14 12:00:36.500'), $this->zone);

        self::assertEquals($this->at('2026-12-14 12:00:35'), $first);
    }

    public function testOldUpdateTimeIsNotARecentWrite(): void
    {
        // update_time 很久以前（直接写库没有更新时间、对账晚了很久）：从现在起算，不补一次早已过去的触发
        $cron = CronExpression::parse('0 0 3 * * ?');

        $first = FirstFire::afterChange($cron, $this->at('2026-12-14 02:59:00'), $this->at('2026-12-14 12:00:00'), $this->zone);

        self::assertEquals($this->at('2026-12-15 03:00:00'), $first);
    }

    public function testWindowBoundary(): void
    {
        $cron = CronExpression::parse('* * * * * ?');
        $now = $this->at('2026-12-14 12:00:20');

        self::assertEquals($this->at('2026-12-14 12:00:10'), FirstFire::afterChange($cron, $this->at('2026-12-14 12:00:10'), $now, $this->zone), '恰好 10 秒仍算刚写入');
        self::assertEquals($this->at('2026-12-14 12:00:21'), FirstFire::afterChange($cron, $this->at('2026-12-14 12:00:09'), $now, $this->zone), '超过 10 秒从现在起算');
    }

    public function testFutureOrMissingUpdateTimeFallsBackToNow(): void
    {
        $cron = CronExpression::parse('0 0 3 * * ?');
        $now = $this->at('2026-12-14 12:00:00');
        $expected = $this->at('2026-12-15 03:00:00');

        self::assertEquals($expected, FirstFire::afterChange($cron, null, $now, $this->zone));
        self::assertEquals($expected, FirstFire::afterChange($cron, $this->at('2026-12-14 12:00:05'), $now, $this->zone));
    }

    public function testNoFirstFireIsNull(): void
    {
        $cron = CronExpression::parse('0 0 12 14 12 ? 2026');

        self::assertNull(FirstFire::afterChange($cron, $this->at('2026-12-14 13:00:00'), $this->at('2026-12-14 13:00:01'), $this->zone));
    }
}
