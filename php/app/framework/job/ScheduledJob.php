<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\job\quartz\CronExpression;

/**
 * 调度中的一个任务：定义、解析好的 Cron 与下一次触发时刻（JobScheduler 的内部状态，next 随触发推进）。
 */
final class ScheduledJob
{
    public function __construct(
        public readonly JobDefinition $definition,
        public readonly CronExpression $cron,
        public \DateTimeImmutable $next,
    ) {}
}
