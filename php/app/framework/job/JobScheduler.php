<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\job\quartz\CronComputeException;
use app\framework\job\quartz\CronExpression;
use Psr\Log\LoggerInterface;

/**
 * 本地模式调度器的状态与决策（Go `framework/job.Scheduler` 的单进程、无 I/O 版本）：哪些任务在调度中、下一次触发是什么时候、
 * 到点时能不能开始执行。不开线程、不开进程、不读时钟——时刻由调用方传入，真正拉起执行进程的是 JobSchedulerRuntime。
 *
 * - 同一处理器（Java 的 JobKey 即处理器名，@DisallowConcurrentExecution）同一时刻只有一个执行：Cron 到点时该处理器仍在
 *   执行（含重试）则跳过本次触发并记日志；手动触发排队，处理器空闲后按先后顺序开始，同一批里先于 Cron 触发。
 * - 触发之后的下一次从当前时刻起算，进程卡顿时错过的触发不补跑；没有下一次（自然耗尽）或计算出错时
 *   移出调度。
 * - 手动触发不重试、不推进 Cron 水位；删除任务取消它排队中、尚未开始的手动触发，暂停不取消。
 * - standby（停止的第一步）后不再触发、不再开始任何执行，排队的手动触发丢弃；已经开始的执行由调用方等待。
 *
 * 不是线程安全的：整个调度器在调度进程的一个事件循环里使用。
 */
final class JobScheduler
{
    /** @var array<int, ScheduledJob> */
    private array $jobs = [];

    /** @var array<string, int> 处理器名 → 正在执行的任务编号 */
    private array $running = [];

    /** @var array<string, list<JobDefinition>> 处理器名 → 排队中的手动触发（先进先出） */
    private array $queued = [];

    private bool $standby = false;

    public function __construct(
        private readonly \DateTimeZone $zone,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * 按定义替换该任务的调度，first 是第一次触发（可能早于调用方的当前时刻，到点判断时立即触发一次）。
     * 停止中不登记。正在执行的处理器与排队中的手动触发不受影响。
     */
    public function schedule(JobDefinition $definition, CronExpression $cron, \DateTimeImmutable $first): bool
    {
        unset($this->jobs[$definition->id]);
        if ($this->standby) {
            return false;
        }
        $this->jobs[$definition->id] = new ScheduledJob($definition, $cron, $first);

        return true;
    }

    /**
     * 暂停：停止该任务的调度；正在执行的处理器与排队中的手动触发不受影响。
     */
    public function unschedule(int $jobId): void
    {
        unset($this->jobs[$jobId]);
    }

    /**
     * 任务已删除：停止调度，并取消它排队中、尚未开始的手动触发。正在执行的处理器不受影响。
     */
    public function remove(int $jobId): void
    {
        unset($this->jobs[$jobId]);
        foreach ($this->queued as $handler => $definitions) {
            $kept = array_values(array_filter($definitions, static fn(JobDefinition $d): bool => $d->id !== $jobId));
            if ($kept === []) {
                unset($this->queued[$handler]);
            } else {
                $this->queued[$handler] = $kept;
            }
        }
    }

    /**
     * 手动触发排队；停止中返回 false。真正开始在下一次 tick（处理器空闲时）。不改 Cron 的下一次触发。
     */
    public function trigger(JobDefinition $definition): bool
    {
        if ($this->standby) {
            return false;
        }
        $this->queued[$definition->handlerName][] = $definition;

        return true;
    }

    /**
     * 到点判断：返回现在应该开始的执行。调用方对每个返回值拉起执行进程，起不来时调用 finished 归还处理器。
     *
     * @param (\Closure(JobDefinition, ?int): string)|null $claim 集群认领。手动触发遇忙锁保留队首，Cron 仅在首次 outside 时延迟重试。
     * @return list<JobExecution>
     */
    public function tick(\DateTimeImmutable $now, ?\Closure $claim = null): array
    {
        if ($this->standby) {
            return [];
        }
        $starts = [];
        foreach (array_keys($this->queued) as $handler) {
            if (isset($this->running[$handler])) {
                continue;
            }
            $definition = $this->queued[$handler][0];
            $status = $claim === null ? 'ok' : $claim($definition, null);
            if ($status === 'busy') {
                continue;
            }
            array_shift($this->queued[$handler]);
            if ($this->queued[$handler] === []) {
                unset($this->queued[$handler]);
            }
            if ($status !== 'ok') {
                continue;
            }
            $this->running[$handler] = $definition->id;
            $starts[] = JobExecution::manual($definition);
        }
        $due = [];
        foreach ($this->jobs as $jobId => $job) {
            if (($job->retryAt ?? $job->next) <= $now) {
                $due[] = $jobId;
            }
        }
        sort($due);
        foreach ($due as $jobId) {
            $job = $this->jobs[$jobId];
            $definition = $job->definition;
            $status = $claim === null ? 'ok' : $claim($definition, $job->next->getTimestamp());
            if ($status === 'outside' && $job->retryAt === null) {
                $job->retryAt = $now->modify('+100 milliseconds');
                continue;
            }
            $job->retryAt = null;
            if ($status !== 'ok') {
                $this->advance($job, $now);
                continue;
            }
            if (isset($this->running[$definition->handlerName])) {
                $this->logger->info('定时任务的处理器仍在执行，跳过本次触发', [
                    'jobId' => $jobId,
                    'handler' => $definition->handlerName,
                    'runningJobId' => $this->running[$definition->handlerName],
                ]);
            } else {
                $this->running[$definition->handlerName] = $jobId;
                $starts[] = JobExecution::cron($definition);
            }
            $this->advance($job, $now);
        }

        return $starts;
    }

    /**
     * 该处理器的执行结束（或没能拉起）：处理器空闲，排队的手动触发在下一次 tick 开始。
     */
    public function finished(string $handlerName): void
    {
        unset($this->running[$handlerName]);
    }

    /**
     * 停止的第一步：不再触发、不再开始执行；调度全部移除，排队的手动触发丢弃（重试等待由执行进程收到信号后结束）。
     * 可重复调用。
     */
    public function standby(): void
    {
        $this->standby = true;
        $this->jobs = [];
        $this->queued = [];
    }

    public function isStandby(): bool
    {
        return $this->standby;
    }

    public function isRunning(string $handlerName): bool
    {
        return isset($this->running[$handlerName]);
    }

    /**
     * 调度中的任务编号，升序。
     *
     * @return list<int>
     */
    public function scheduledIds(): array
    {
        $ids = array_keys($this->jobs);
        sort($ids);

        return $ids;
    }

    /**
     * 调度中或有排队中手动触发的任务编号，升序（「同步」据此找出库里已经没有的任务）。
     *
     * @return list<int>
     */
    public function knownIds(): array
    {
        $ids = array_keys($this->jobs);
        foreach ($this->queued as $definitions) {
            foreach ($definitions as $definition) {
                $ids[] = $definition->id;
            }
        }
        $ids = array_unique($ids);
        sort($ids);

        return $ids;
    }

    /**
     * 下一次触发时刻；没有调度时为 null。
     */
    public function nextFire(int $jobId): ?\DateTimeImmutable
    {
        return ($this->jobs[$jobId] ?? null)?->next;
    }

    /**
     * tick 只推进已到期的任务，从当前时刻起算，没有下一次或计算出错时移出调度。
     */
    private function advance(ScheduledJob $job, \DateTimeImmutable $now): void
    {
        $jobId = $job->definition->id;
        try {
            $next = $job->cron->nextValidTimeAfter($now, $this->zone);
        } catch (CronComputeException $e) {
            $this->logger->error('定时任务计算下一次触发时间失败，停止调度', ['jobId' => $jobId, 'error' => $e->getMessage()]);
            unset($this->jobs[$jobId]);

            return;
        }
        if ($next === null) {
            $this->logger->info('定时任务没有下一次触发时间，停止调度', ['jobId' => $jobId]);
            unset($this->jobs[$jobId]);

            return;
        }
        $job->next = $next;
    }
}
