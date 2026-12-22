<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\db\Db;
use app\framework\job\JobDefinition;
use app\infra\enums\JobStatus;

/**
 * infra_job 的一行（Java JobDO，@TenantIgnore，没有 tenant_id，所有租户共用）。
 */
final readonly class JobDO
{
    public function __construct(
        public int $id,
        public string $name,
        public int $status,
        public string $handlerName,
        public ?string $handlerParam,
        public string $cronExpression,
        public int $retryCount,
        public int $retryInterval,
        public int $monitorTimeout,
        public ?\DateTimeImmutable $createTime,
        public ?\DateTimeImmutable $updateTime = null,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (string) $row['name'],
            (int) $row['status'],
            (string) $row['handler_name'],
            $row['handler_param'] === null ? null : (string) $row['handler_param'],
            (string) $row['cron_expression'],
            (int) $row['retry_count'],
            (int) $row['retry_interval'],
            (int) $row['monitor_timeout'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
            Db::parseTime(isset($row['update_time']) ? (string) $row['update_time'] : null, $zone),
        );
    }

    /**
     * 调度用的定义：只有开启状态的任务参与调度；update_time 是对账判断「刚写入」的依据（FirstFire）。
     */
    public function toDefinition(): JobDefinition
    {
        return new JobDefinition(
            $this->id,
            $this->handlerName,
            $this->handlerParam,
            $this->cronExpression,
            $this->retryCount,
            $this->retryInterval,
            $this->status === JobStatus::NORMAL,
            $this->updateTime,
        );
    }

    /**
     * JobRespVO。
     *
     * @return array{
     *     id: int, name: string, status: int, handlerName: string, handlerParam: ?string, cronExpression: string,
     *     retryCount: int, retryInterval: int, monitorTimeout: int, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'name' => $this->name,
            'status' => $this->status,
            'handlerName' => $this->handlerName,
            'handlerParam' => $this->handlerParam,
            'cronExpression' => $this->cronExpression,
            'retryCount' => $this->retryCount,
            'retryInterval' => $this->retryInterval,
            'monitorTimeout' => $this->monitorTimeout,
            'createTime' => $this->createTime,
        ];
    }
}
