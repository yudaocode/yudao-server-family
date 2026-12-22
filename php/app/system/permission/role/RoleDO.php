<?php

declare(strict_types=1);

namespace app\system\permission\role;

use app\framework\db\Db;
use app\framework\db\JsonLongSet;

/**
 * system_role 的一行（Java RoleDO，带 tenant_id）。data_scope_dept_ids 是 `Set<Long>` + JacksonTypeHandler（JSON 数组文本）。
 */
final readonly class RoleDO
{
    /**
     * @param list<int|null>|null $dataScopeDeptIds null 成员照读、照展示（JacksonTypeHandler）
     */
    public function __construct(
        public int $id,
        public string $code,
        public int $status,
        public string $name = '',
        public int $sort = 0,
        public ?int $dataScope = null,
        public ?array $dataScopeDeptIds = null,
        public ?int $type = null,
        public ?string $remark = null,
        public ?\DateTimeImmutable $createTime = null,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, ?\DateTimeZone $zone = null): self
    {
        $zone ??= new \DateTimeZone(date_default_timezone_get());

        return new self(
            (int) $row['id'],
            (string) $row['code'],
            (int) $row['status'],
            (string) ($row['name'] ?? ''),
            (int) ($row['sort'] ?? 0),
            isset($row['data_scope']) ? (int) $row['data_scope'] : null,
            JsonLongSet::decodeKeepNull(isset($row['data_scope_dept_ids']) ? (string) $row['data_scope_dept_ids'] : null),
            isset($row['type']) ? (int) $row['type'] : null,
            isset($row['remark']) ? (string) $row['remark'] : null,
            Db::parseTime(isset($row['create_time']) ? (string) $row['create_time'] : null, $zone),
        );
    }

    /**
     * RoleRespVO（dataScopeDeptIds 为 null 时输出 null：空白列读成 null）。
     *
     * @return array{
     *     id: int, name: string, code: string, sort: int, status: int, type: ?int, remark: ?string, dataScope: ?int,
     *     dataScopeDeptIds: list<int|null>|null, createTime: ?\DateTimeImmutable,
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
            'type' => $this->type,
            'remark' => $this->remark,
            'dataScope' => $this->dataScope,
            'dataScopeDeptIds' => $this->dataScopeDeptIds,
            'createTime' => $this->createTime,
        ];
    }
}
