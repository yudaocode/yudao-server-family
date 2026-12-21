<?php

declare(strict_types=1);

namespace app\framework\job;

/**
 * 调度进程读取任务定义的来源，由 infra 实现（读 infra_job 里未删除的行）。只读，调度进程不写业务表。
 */
interface JobDefinitionSource
{
    /**
     * 全部未删除的任务（含暂停的），按编号升序。读库失败时抛异常，调用方保留当前调度。
     *
     * @return list<JobDefinition>
     */
    public function loadAll(): array;

    public function find(int $id): ?JobDefinition;
}
