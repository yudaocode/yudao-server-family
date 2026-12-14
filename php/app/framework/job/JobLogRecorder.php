<?php

declare(strict_types=1);

namespace app\framework\job;

/**
 * 执行日志的写入（Java JobLogFrameworkService），由 infra 的 JobLogService 实现；只有执行进程调用，
 * 调度进程不写日志。
 */
interface JobLogRecorder
{
    /**
     * 写一条运行中的日志，返回日志编号。
     */
    public function createJobLog(int $jobId, \DateTimeInterface $beginTime, string $handlerName, ?string $handlerParam, int $executeIndex): int;

    /**
     * 写结束时间、时长（毫秒）、状态与结果；result 为 null 时不写结果。
     */
    public function updateJobLogResult(int $logId, \DateTimeInterface $endTime, int $duration, bool $success, ?string $result): void;
}
