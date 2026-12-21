<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\job\JobDefinition;
use app\framework\job\JobDefinitionSource;
use think\db\ConnectionInterface;

/**
 * 调度进程读取任务定义的来源：infra_job 里全部未删除的行（含暂停的）。只读。
 */
final class JobDefinitions implements JobDefinitionSource
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly JobRepository $repository,
    ) {}

    public function find(int $id): ?JobDefinition
    {
        return $this->repository->selectById($this->conn, $id)?->toDefinition();
    }

    public function loadAll(): array
    {
        return array_map(
            static fn(JobDO $job) => $job->toDefinition(),
            $this->repository->selectAll($this->conn),
        );
    }
}
