<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\job\quartz\CronComputeException;
use app\framework\job\quartz\CronExpression;
use app\framework\job\quartz\InvalidCronException;
use Psr\Log\LoggerInterface;

/**
 * 按 infra_job 对齐调度：FPM 只写库，调度进程靠定期（和「同步」时立即）读库得知任务的增删改、启停。
 *
 * 三种对齐，规则同 Go 第 9 节：
 * - startup：启动时。只调度处理器已登记的开启任务（根 SQL 里有开启的其它模块任务，如每 5 秒的 ai2IndexJob，全部调度会不断写
 *   失败日志），未登记的跳过并记警告；第一次触发从当前时刻起算，停机期间错过的不补跑。
 * - delta：运行期间的定期对账。只处理相对上一次对账新增、摘要（开关、处理器、参数、Cron、重试）改变的任务，和库里已经没有
 *   的任务（取消调度与排队的手动触发）；新增、改变的任务按 FirstFire::afterChange 取第一次触发，同样只调度处理器已登记的开启
 *   任务。摘要没变的任务不动，所以「同步」调度的未登记处理器任务不会被对账撤掉。暂停后再开启按开启时刻重新起算，不补跑。
 * - sync：「同步」。按库全量重建，开启的任务（含处理器未登记的，到点由执行进程写失败日志）从当前时刻起算重新调度，暂停的停止
 *   调度，库里已经没有的（含只有排队中手动触发的）按删除处理。
 *
 * 表达式不能解析（直接写库的坏数据）、没有下一次触发或计算出错的任务不调度。
 */
final class JobReconciler
{
    /** @var array<int, string> 上一次对账看到的任务编号 → 摘要 */
    private array $known = [];

    public function __construct(
        private readonly JobScheduler $scheduler,
        private readonly JobHandlerRegistry $handlers,
        private readonly \DateTimeZone $zone,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * @param list<JobDefinition> $rows
     * @return int 调度中的任务数
     */
    public function startup(array $rows, \DateTimeImmutable $now): int
    {
        return $this->align($rows, $now, 'startup');
    }

    /**
     * @param list<JobDefinition> $rows
     * @return int 调度中的任务数
     */
    public function reconcile(array $rows, \DateTimeImmutable $now): int
    {
        return $this->align($rows, $now, 'delta');
    }

    /**
     * @param list<JobDefinition> $rows
     * @return int 调度中的任务数
     */
    public function sync(array $rows, \DateTimeImmutable $now): int
    {
        return $this->align($rows, $now, 'sync');
    }

    /**
     * @param list<JobDefinition> $rows
     */
    private function align(array $rows, \DateTimeImmutable $now, string $mode): int
    {
        $present = [];
        foreach ($rows as $row) {
            $present[$row->id] = true;
        }
        // 含只有排队中手动触发的任务：库里已经删除（含直接写库）时取消这些排队
        foreach (array_unique(array_merge($this->scheduler->knownIds(), array_keys($this->known))) as $id) {
            if (!isset($present[$id])) {
                $this->logger->info('定时任务已不在库中，停止调度', ['jobId' => $id]);
                $this->scheduler->remove($id);
                unset($this->known[$id]);
            }
        }
        foreach ($rows as $row) {
            $signature = $row->signature();
            if ($mode === 'delta' && ($this->known[$row->id] ?? null) === $signature) {
                continue;
            }
            $this->known[$row->id] = $signature;
            $this->apply($row, $now, $mode);
        }

        return count($this->scheduler->scheduledIds());
    }

    private function apply(JobDefinition $row, \DateTimeImmutable $now, string $mode): void
    {
        if (!$row->enabled) {
            $this->scheduler->unschedule($row->id);

            return;
        }
        if (!$this->handlers->has($row->handlerName)) {
            if ($mode !== 'sync') {
                $this->logger->warning('定时任务的处理器未登记，不调度；「同步」后按 Java 调度，到点写失败日志', [
                    'jobId' => $row->id,
                    'handler' => $row->handlerName,
                ]);
                $this->scheduler->unschedule($row->id);

                return;
            }
            $this->logger->warning('定时任务的处理器未登记，到点将写失败日志', ['jobId' => $row->id, 'handler' => $row->handlerName]);
        }
        try {
            $cron = CronExpression::parse($row->cronExpression);
            $first = $mode === 'delta'
                ? FirstFire::afterChange($cron, $row->updateTime, $now, $this->zone)
                : FirstFire::afterNow($cron, $now, $this->zone);
        } catch (InvalidCronException $e) {
            $this->logger->warning('定时任务的 CRON 表达式不正确，不调度', ['jobId' => $row->id, 'reason' => $e->getReason()]);
            $this->scheduler->unschedule($row->id);

            return;
        } catch (CronComputeException $e) {
            $this->logger->error('定时任务计算第一次触发时间失败，不调度', ['jobId' => $row->id, 'error' => $e->getMessage()]);
            $this->scheduler->unschedule($row->id);

            return;
        }
        if ($first === null) {
            $this->logger->info('定时任务没有下一次触发时间，不调度', ['jobId' => $row->id]);
            $this->scheduler->unschedule($row->id);

            return;
        }
        $this->scheduler->schedule($row, $cron, $first);
    }
}
