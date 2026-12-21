<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\job\quartz\CronExpression;

/**
 * 调度中的一个任务：定义、解析好的 Cron 与下一次触发时刻（JobScheduler 的内部状态，next 随触发推进）。
 */
final class ScheduledJob
{
    /** Redis 时钟略慢时，保留原计划秒数，等下一个调度周期再确认一次。 */
    public ?\DateTimeImmutable $retryAt = null;

    public function __construct(
        public readonly JobDefinition $definition,
        public readonly CronExpression $cron,
        public \DateTimeImmutable $next,
    ) {}
}
