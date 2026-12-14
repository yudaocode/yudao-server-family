<?php

declare(strict_types=1);

namespace app\framework\job;

/**
 * 调度用到的任务定义（infra_job 的一行里与调度有关的列）。framework 不引用业务，由 infra 把行转成这个值对象
 * （JobDefinitionSource）。
 */
final readonly class JobDefinition
{
    public function __construct(
        public int $id,
        public string $handlerName,
        public ?string $handlerParam,
        public string $cronExpression,
        public int $retryCount,
        public int $retryInterval,
        public bool $enabled = true,
        public ?\DateTimeImmutable $updateTime = null,
    ) {}

    /**
     * 与调度有关的列的摘要：对账时摘要没变就不动该任务的调度（任务名、监控超时、更新时间等不影响调度）。
     */
    public function signature(): string
    {
        return hash('sha256', serialize([
            $this->enabled,
            $this->handlerName,
            $this->handlerParam,
            $this->cronExpression,
            $this->retryCount,
            $this->retryInterval,
        ]));
    }
}
