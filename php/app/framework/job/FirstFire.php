<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\job\quartz\CronExpression;

/**
 * 第一次触发时刻的计算（调度进程对账时用，php/AGENTS.md 第 9 节「调度」）。
 *
 * 启动与「同步」：从当前时刻起算（Go 的 `Schedule`），停机期间错过的触发不补跑。
 *
 * 运行期间对账发现新增或改动的任务：写库是 FPM 做的，调度进程至多晚一个对账间隔才看到。仿 Quartz CronTrigger 的第一次触发
 * （`getFireTimeAfter(startTime - 1s)`）与 Go 的 `ScheduleFirst`：以该行的 `update_time`（写库时刻，按秒截断）减 1 秒为
 * 起点取下一次有效触发，所以写库当秒的触发也算；这一时刻已过（写库与对账之间过去了）时调度器立即触发一次（Cron 触发器
 * 默认的 misfire 策略 FIRE_ONCE_NOW），之后从当前时刻起算——一次性表达式（指定到秒与年份）不会因对账延迟而丢掉唯一的触发。
 * `update_time` 比当前时刻早超过 RECENT_WRITE_SECONDS 秒（直接写库没有更新时间、对账晚了很久）、或者在未来（时钟不一致）时
 * 不能代表「刚写入」，按当前时刻起算，避免对老行补一次早已过去的触发。
 */
final class FirstFire
{
    /** update_time 距今不超过这个秒数才当作刚写入的。 */
    public const int RECENT_WRITE_SECONDS = 10;

    /**
     * 启动、「同步」：当前时刻之后的第一次触发；没有时为 null。
     *
     * @throws \app\framework\job\quartz\CronComputeException 计算时 Java 会抛运行时异常
     */
    public static function afterNow(CronExpression $cron, \DateTimeImmutable $now, \DateTimeZone $zone): ?\DateTimeImmutable
    {
        return $cron->nextValidTimeAfter($now, $zone);
    }

    /**
     * 运行期间对账发现的新增或改动：见类注释。返回值可能早于 $now（已过时，调度器立即触发一次）。
     *
     * @throws \app\framework\job\quartz\CronComputeException
     */
    public static function afterChange(CronExpression $cron, ?\DateTimeImmutable $updateTime, \DateTimeImmutable $now, \DateTimeZone $zone): ?\DateTimeImmutable
    {
        if ($updateTime === null) {
            return $cron->nextValidTimeAfter($now, $zone);
        }
        $age = $now->getTimestamp() - $updateTime->getTimestamp();
        if ($age < 0 || $age > self::RECENT_WRITE_SECONDS) {
            return $cron->nextValidTimeAfter($now, $zone);
        }

        return $cron->nextValidTimeAfter($updateTime->modify('-1 second'), $zone);
    }
}
