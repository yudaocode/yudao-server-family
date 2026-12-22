<?php

declare(strict_types=1);

namespace app\framework\job;

use Psr\Log\LoggerInterface;

/**
 * 调度进程拉起、监视执行进程（`php think yudao:job-run`）：每次执行一个独立的操作系统进程，处理器阻塞不影响调度时钟。
 *
 * 命令以数组交给 proc_open（不经 shell）；执行描述（任务编号、处理器名、参数、重试）从子进程的标准输入以 JSON 写入后关闭，
 * 不放进命令行（避免 ps 里看到参数）；子进程的标准输出、标准错误接到调度进程的标准错误（容器日志）。同一处理器同一时刻
 * 至多一个执行进程（由 JobScheduler 保证），所以按处理器名索引。结束靠轮询 proc_get_status，不依赖 SIGCHLD。
 */
final class JobProcessSupervisor
{
    /** @var array<string, array{process: resource, jobId: int, pid: int, startedAt: float, killAt: ?float}> 处理器名 → 执行进程 */
    private array $children = [];

    /**
     * @param list<string> $command 执行进程的命令与参数
     */
    public function __construct(
        private readonly array $command,
        private readonly string $workingDirectory,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * 拉起执行进程并写入执行描述；起不来返回 false。
     */
    public function start(JobExecution $execution, ?string $token = null): bool
    {
        $pipes = [];
        $process = @proc_open($this->command, [0 => ['pipe', 'r'], 1 => STDERR, 2 => STDERR], $pipes, $this->workingDirectory);
        if (!is_resource($process)) {
            $this->logger->error('拉起定时任务执行进程失败', ['jobId' => $execution->jobId, 'handler' => $execution->handlerName]);

            return false;
        }
        $status = proc_get_status($process);
        $json = $execution->toJson($token);
        try {
            $written = @fwrite($pipes[0], $json);
        } finally {
            @fclose($pipes[0]);
        }
        // 阻塞管道上 fwrite 写不完只会是出错（子进程已退出等），短写同样按失败：执行进程读到的 JSON 不完整
        if ($written !== strlen($json)) {
            $this->logger->error('向定时任务执行进程写入执行描述失败', ['jobId' => $execution->jobId, 'handler' => $execution->handlerName]);
            proc_terminate($process, SIGKILL);
            proc_close($process);

            return false;
        }
        $this->children[$execution->handlerName] = [
            'process' => $process,
            'jobId' => $execution->jobId,
            'pid' => $status['pid'],
            'startedAt' => microtime(true),
            'killAt' => null,
        ];
        $this->logger->info('定时任务开始执行', [
            'jobId' => $execution->jobId,
            'handler' => $execution->handlerName,
            'manual' => $execution->manual,
            'pid' => $status['pid'],
        ]);

        return true;
    }

    /**
     * 回收已经结束的执行进程，返回它们的处理器名；退出码非 0 记错误日志（执行进程自己写的执行日志不受影响）。
     * terminate 之后超过宽限仍未退出的在这里 SIGKILL。
     *
     * @return list<string>
     */
    public function poll(): array
    {
        $finished = [];
        foreach ($this->children as $handler => $child) {
            $status = proc_get_status($child['process']);
            if ($status['running']) {
                if ($child['killAt'] !== null && microtime(true) >= $child['killAt']) {
                    $this->children[$handler]['killAt'] = null;
                    $this->logger->error('定时任务执行进程没有响应 SIGTERM，发送 SIGKILL', ['jobId' => $child['jobId'], 'handler' => $handler]);
                    proc_terminate($child['process'], SIGKILL);
                }
                continue;
            }
            $exitCode = $status['exitcode'];
            proc_close($child['process']);
            unset($this->children[$handler]);
            $finished[] = $handler;
            if ($exitCode !== 0) {
                $this->logger->error('定时任务执行进程异常退出', [
                    'jobId' => $child['jobId'],
                    'handler' => $handler,
                    'exitCode' => $exitCode,
                ]);
            } else {
                $this->logger->info('定时任务执行结束', [
                    'jobId' => $child['jobId'],
                    'handler' => $handler,
                    'millis' => (int) round((microtime(true) - $child['startedAt']) * 1000),
                ]);
            }
        }

        return $finished;
    }

    /**
     * 不阻塞地终止一个执行进程：先 SIGTERM，超过 graceSeconds 由 poll 发 SIGKILL。
     */
    public function terminate(string $handler, float $graceSeconds): void
    {
        if (!isset($this->children[$handler])) {
            return;
        }
        $this->children[$handler]['killAt'] = microtime(true) + $graceSeconds;
        proc_terminate($this->children[$handler]['process'], SIGTERM);
    }

    public function count(): int
    {
        return count($this->children);
    }

    /**
     * 向全部执行进程发信号（SIGUSR1：不再开始新的尝试；SIGTERM、SIGKILL：终止）。
     */
    public function signalAll(int $signal): void
    {
        foreach ($this->children as $child) {
            proc_terminate($child['process'], $signal);
        }
    }

    /**
     * 停止时回收：先等执行进程自己结束至多 graceSeconds，再 SIGTERM 并至多等 termSeconds，仍不退出的 SIGKILL。
     * 阻塞调用，只在调度进程停止时使用；返回被回收的处理器名（进程停止时调度器已 standby，不再用它们）。
     *
     * @return list<string>
     */
    public function shutdown(float $graceSeconds, float $termSeconds): array
    {
        $finished = [];
        $this->signalAll(SIGUSR1);
        $finished = array_merge($finished, $this->waitUntil($graceSeconds));
        if ($this->children !== []) {
            $this->logger->warning('停止调度：等待执行进程超时，发送 SIGTERM', ['count' => count($this->children)]);
            $this->signalAll(SIGTERM);
            $finished = array_merge($finished, $this->waitUntil($termSeconds));
        }
        if ($this->children !== []) {
            $this->logger->error('停止调度：执行进程仍未退出，发送 SIGKILL', ['count' => count($this->children)]);
            $this->signalAll(SIGKILL);
            $finished = array_merge($finished, $this->waitUntil(1.0));
        }

        return $finished;
    }

    /**
     * @return list<string>
     */
    private function waitUntil(float $seconds): array
    {
        $finished = [];
        $deadline = microtime(true) + $seconds;
        while (true) {
            $finished = array_merge($finished, $this->poll());
            if ($this->children === [] || microtime(true) >= $deadline) {
                return $finished;
            }
            usleep(50_000);
        }
    }
}
