<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\db\Db;

/**
 * infra_job_log 的一行（Java JobLogDO，@TenantIgnore，没有 tenant_id）。
 */
final readonly class JobLogDO
{
    public function __construct(
        public int $id,
        public int $jobId,
        public string $handlerName,
        public ?string $handlerParam,
        public int $executeIndex,
        public ?\DateTimeImmutable $beginTime,
        public ?\DateTimeImmutable $endTime,
        public ?int $duration,
        public int $status,
        public ?string $result,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (int) $row['job_id'],
            (string) $row['handler_name'],
            $row['handler_param'] === null ? null : (string) $row['handler_param'],
            (int) $row['execute_index'],
            Db::parseTime($row['begin_time'] === null ? null : (string) $row['begin_time'], $zone),
            Db::parseTime($row['end_time'] === null ? null : (string) $row['end_time'], $zone),
            $row['duration'] === null ? null : (int) $row['duration'],
            (int) $row['status'],
            $row['result'] === null ? null : (string) $row['result'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * JobLogRespVO。
     *
     * @return array{
     *     id: int, jobId: int, handlerName: string, handlerParam: ?string, executeIndex: int,
     *     beginTime: ?\DateTimeImmutable, endTime: ?\DateTimeImmutable, duration: ?int, status: int, result: ?string,
     *     createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'jobId' => $this->jobId,
            'handlerName' => $this->handlerName,
            'handlerParam' => $this->handlerParam,
            'executeIndex' => $this->executeIndex,
            'beginTime' => $this->beginTime,
            'endTime' => $this->endTime,
            'duration' => $this->duration,
            'status' => $this->status,
            'result' => $this->result,
            'createTime' => $this->createTime,
        ];
    }
}
