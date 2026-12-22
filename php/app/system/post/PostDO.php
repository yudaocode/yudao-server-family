<?php

declare(strict_types=1);

namespace app\system\post;

use app\framework\db\Db;

/**
 * system_post 的一行（Java PostDO，带 tenant_id，不受部门数据权限约束）。
 */
final readonly class PostDO
{
    public function __construct(
        public int $id,
        public string $name,
        public string $code,
        public int $sort,
        public int $status,
        public ?string $remark,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (string) $row['name'],
            (string) $row['code'],
            (int) $row['sort'],
            (int) $row['status'],
            $row['remark'] === null ? null : (string) $row['remark'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * PostRespVO。
     *
     * @return array{
     *     id: int, name: string, code: string, sort: int, status: int, remark: ?string,
     *     createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'name' => $this->name,
            'code' => $this->code,
            'sort' => $this->sort,
            'status' => $this->status,
            'remark' => $this->remark,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * PostSimpleRespVO。
     *
     * @return array{id: int, name: string}
     */
    public function toSimpleRespVO(): array
    {
        return ['id' => $this->id, 'name' => $this->name];
    }
}
