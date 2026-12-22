<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\job\quartz\CronExpression;

/**
 * 调度中的一个任务：定义、解析好的 Cron 与下一次触发时刻（JobScheduler 的内部状态，next 随触发推进）。
 */
final class ScheduledJob
{
    /** 集群认领尚早或 Redis 故障时，保留原计划时刻，到这个时刻再认领。 */
    public ?\DateTimeImmutable $retryAt = null;

    /** 本次计划时刻曾因 Redis 时钟尚早而等待。 */
    public bool $early = false;

    public function __construct(
        public readonly JobDefinition $definition,
        public readonly CronExpression $cron,
        public \DateTimeImmutable $next,
    ) {}
}
