<?php

declare(strict_types=1);

namespace app\framework\job;

use Psr\Log\LoggerInterface;

/**
 * 在执行进程里完成一次执行：Java `JobHandlerInvoker#executeInternal` 与 `handleException`。
 *
 * 每次尝试先写一条运行中的日志（`execute_index` 从 1 递增）、再运行处理器、最后写结果：成功时结果是处理器的返回值
 * （null 不写），失败时是 `RootCauseMessage`；写日志失败时不运行处理器、按失败处理，结果写回失败只记应用日志（日志停在运行中，
 * 同 Java）。失败后按重试次数与间隔（毫秒）重试，只有 Cron 触发带重试参数，手动触发不重试（JobExecution）。
 *
 * 停止：requestStandby（调度进程停止的第一步，SIGUSR1）后不再开始新的尝试，重试等待立即结束；requestTerminate（SIGTERM）
 * 在此之外，处理器运行期间由信号处理函数抛出 JobTerminatedException 中断它，让结果照常记为失败；处理器捕获了这个异常
 * 仍正常返回时，同样按终止记为失败，不记成功。
 */
final class JobExecutor
{
    /** 重试等待的检查粒度（微秒）：收到停止信号后最多晚这么久结束等待。 */
    private const int WAIT_SLICE_MICROS = 50_000;

    /** Redis 故障时确认租约的次数。 */
    private const int LEASE_ATTEMPTS = 5;

    private bool $standby = false;

    private bool $terminated = false;

    private bool $inHandler = false;

    /**
     * @param \Closure(): \DateTimeImmutable $now
     * @param \Closure(int): void $sleep 睡眠指定的微秒数（测试注入）
     */
    public function __construct(
        private readonly JobHandlerRegistry $handlers,
        private readonly JobLogRecorder $logs,
        private readonly LoggerInterface $logger,
        private readonly \Closure $now,
        private readonly ?\Closure $sleep = null,
    ) {}

    /**
     * @return int 实际做了几次尝试（含没能写日志的）
     */
    public function run(JobExecution $execution, ?JobLease $lease = null): int
    {
        $attempts = 0;
        for ($refireCount = 0;; $refireCount++) {
            if ($this->standby) {
                return $attempts;
            }
            if ($lease !== null && !$this->confirmLease($execution, $lease)) {
                return $attempts;
            }
            $success = $this->attempt($execution, $refireCount + 1);
            $attempts++;
            if ($success || $refireCount >= $execution->retryCount) {
                return $attempts;
            }
            $this->waitBeforeRetry($execution->retryInterval);
        }
    }

    /**
     * 每次尝试前确认仍持有租约。Redis 故障时不能当作仍持锁，间隔 1 秒再确认，共 LEASE_ATTEMPTS 次，仍无法确认就不执行；
     * 等待期间由调度进程续租，失锁时它会发 SIGTERM 结束等待。
     */
    private function confirmLease(JobExecution $execution, JobLease $lease): bool
    {
        for ($i = 1; !$this->standby; $i++) {
            try {
                if ($lease->renew()) {
                    return true;
                }
                $this->logger->warning('定时任务失去租约，停止执行', ['jobId' => $execution->jobId]);

                return false;
            } catch (\Throwable $e) {
                $this->logger->error('定时任务确认租约失败', ['jobId' => $execution->jobId, 'attempt' => $i, 'error' => $e->getMessage()]);
                if ($i >= self::LEASE_ATTEMPTS) {
                    return false;
                }
                $this->waitBeforeRetry(1000);
            }
        }

        return false;
    }

    /**
     * 调度进程停止的第一步：不再开始新的尝试，重试等待结束；正在运行的处理器继续。
     */
    public function requestStandby(): void
    {
        $this->standby = true;
    }

    /**
     * 终止：同 requestStandby，并且处理器运行期间抛出 JobTerminatedException 中断它（由信号处理函数调用）。
     *
     * @throws JobTerminatedException
     */
    public function requestTerminate(): void
    {
        $this->standby = true;
        $this->terminated = true;
        if ($this->inHandler) {
            throw new JobTerminatedException();
        }
    }

    private function terminationRequested(): bool
    {
        return $this->terminated;
    }

    private function attempt(JobExecution $execution, int $executeIndex): bool
    {
        $begin = ($this->now)();
        $logId = 0;
        $result = null;
        $failure = null;
        try {
            $logId = $this->logs->createJobLog($execution->jobId, $begin, $execution->handlerName, $execution->handlerParam, $executeIndex);
        } catch (\Throwable $e) {
            $this->logger->error('创建定时任务日志失败', ['jobId' => $execution->jobId, 'error' => $e::class . ': ' . $e->getMessage()]);
            $failure = $e;
        }
        if ($failure === null) {
            try {
                if ($this->terminated) {
                    throw new JobTerminatedException();
                }
                $handler = $this->handlers->get($execution->handlerName) ?? throw new NoSuchBeanDefinitionException($execution->handlerName);
                $this->inHandler = true;
                $result = $handler->execute($execution->handlerParam);
                if ($this->terminationRequested()) {
                    // 处理器吞掉了终止异常仍正常返回：终止已经发生，不记成功（标记由信号处理函数在处理器运行期间改写）
                    throw new JobTerminatedException();
                }
            } catch (\Throwable $e) {
                $failure = $e;
            } finally {
                $this->inHandler = false;
            }
        }
        $end = ($this->now)();
        $success = $failure === null;
        if ($failure !== null) {
            $result = RootCauseMessage::of($failure);
            $this->logger->warning('定时任务执行失败', [
                'jobId' => $execution->jobId,
                'handler' => $execution->handlerName,
                'executeIndex' => $executeIndex,
                'rootCause' => $result,
            ]);
        }
        if ($logId !== 0) {
            try {
                $this->logs->updateJobLogResult($logId, $end, self::millisBetween($begin, $end), $success, $result);
            } catch (\Throwable $e) {
                $this->logger->error('记录定时任务执行日志失败', [
                    'jobId' => $execution->jobId,
                    'logId' => $logId,
                    'success' => $success,
                    'error' => $e::class . ': ' . $e->getMessage(),
                ]);
            }
        }

        return $success;
    }

    private function waitBeforeRetry(int $intervalMillis): void
    {
        $remaining = max(0, $intervalMillis) * 1000;
        while ($remaining > 0 && !$this->standby) {
            $slice = min($remaining, self::WAIT_SLICE_MICROS);
            if ($this->sleep === null) {
                usleep($slice);
            } else {
                ($this->sleep)($slice);
            }
            $remaining -= $slice;
        }
    }

    private static function millisBetween(\DateTimeImmutable $begin, \DateTimeImmutable $end): int
    {
        return (int) $end->format('Uv') - (int) $begin->format('Uv');
    }
}
