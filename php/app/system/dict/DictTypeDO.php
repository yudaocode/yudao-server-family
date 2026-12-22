<?php

declare(strict_types=1);

namespace app\system\dict;

use app\framework\db\Db;

/**
 * system_dict_type 的一行（Java DictTypeDO，@TenantIgnore，没有 tenant_id）。
 */
final readonly class DictTypeDO
{
    public function __construct(
        public int $id,
        public string $name,
        public string $type,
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
            (string) $row['type'],
            (int) $row['status'],
            $row['remark'] === null ? null : (string) $row['remark'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * DictTypeRespVO。
     *
     * @return array{
     *     id: int, name: string, type: string, status: int, remark: ?string, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'name' => $this->name,
            'type' => $this->type,
            'status' => $this->status,
            'remark' => $this->remark,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * DictTypeSimpleRespVO。
     *
     * @return array{id: int, name: string, type: string}
     */
    public function toSimpleRespVO(): array
    {
        return ['id' => $this->id, 'name' => $this->name, 'type' => $this->type];
    }
}
