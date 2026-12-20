<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\db\Db;
use app\framework\job\JobLogRecorder;
use app\framework\web\PageParam;
use app\infra\enums\JobLogStatus;
use think\db\ConnectionInterface;

/**
 * 定时任务执行日志（Java JobLogServiceImpl）。createJobLog、updateJobLogResult 是执行进程写日志的入口，管理端只读。
 */
final class JobLogService implements JobLogRecorder
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly JobLogRepository $repository,
    ) {}

    /**
     * JobLogServiceImpl#createJobLog：写一条 RUNNING 日志，result 不写（列默认空串）。
     */
    public function createJobLog(int $jobId, \DateTimeInterface $beginTime, string $handlerName, ?string $handlerParam, int $executeIndex): int
    {
        return $this->repository->insert($this->conn, [
            'job_id' => $jobId,
            'handler_name' => $handlerName,
            'handler_param' => $handlerParam,
            'execute_index' => $executeIndex,
            'begin_time' => Db::formatTime($beginTime),
            'status' => JobLogStatus::RUNNING,
        ]);
    }

    /**
     * JobLogServiceImpl#updateJobLogResultAsync：写结束时间、时长、状态与结果；result 为 null 时不写（updateById 跳过
     * null）。
     */
    public function updateJobLogResult(int $logId, \DateTimeInterface $endTime, int $duration, bool $success, ?string $result): void
    {
        $values = [
            'end_time' => Db::formatTime($endTime),
            'duration' => $duration,
            'status' => $success ? JobLogStatus::SUCCESS : JobLogStatus::FAILURE,
        ];
        if ($result !== null) {
            $values['result'] = $result;
        }
        $this->repository->updateById($this->conn, $logId, $values);
    }

    /**
     * JobLogServiceImpl#cleanJobLog：物理删除创建时间早于 exceedDay 天前的日志，每批 deleteLimit 行。
     */
    public function cleanJobLog(int $exceedDay, int $deleteLimit): int
    {
        return $this->repository->cleanBefore($this->conn, $exceedDay, $deleteLimit);
    }

    public function getJobLog(int $id): ?JobLogDO
    {
        return $this->repository->selectById($this->conn, $id);
    }

    /**
     * @return array{0: int, 1: list<JobLogDO>}
     */
    public function getJobLogPage(PageParam $page, ?int $jobId, ?string $handlerName, ?\DateTimeImmutable $beginTime, ?\DateTimeImmutable $endTime, ?int $status): array
    {
        return $this->repository->selectPage($this->conn, $page, $jobId, $handlerName, $beginTime, $endTime, $status);
    }
}
