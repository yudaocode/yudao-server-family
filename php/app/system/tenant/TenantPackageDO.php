<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\db\Db;
use app\framework\db\JsonLongSet;

/**
 * system_tenant_package 的一行（Java TenantPackageDO，@TenantIgnore）。menu_ids 是 JacksonTypeHandler 的 `Set<Long>` 列：
 * 历史数据里的 null 成员照 Java 保留（详情、分页原样返回 null；改套餐时参与变化判断；写租户管理员角色菜单时失败回滚）。
 */
final readonly class TenantPackageDO
{
    /**
     * @param list<int|null>|null $menuIds
     */
    public function __construct(
        public int $id,
        public string $name,
        public int $status,
        public ?string $remark,
        public ?array $menuIds,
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
            (int) $row['status'],
            isset($row['remark']) ? (string) $row['remark'] : null,
            JsonLongSet::decodeKeepNull(isset($row['menu_ids']) ? (string) $row['menu_ids'] : null),
            Db::parseTime(isset($row['create_time']) ? (string) $row['create_time'] : null, $zone),
        );
    }

    /**
     * TenantPackageRespVO。
     *
     * @return array{
     *     id: int, name: string, status: int, remark: ?string, menuIds: list<int|null>|null,
     *     createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'name' => $this->name,
            'status' => $this->status,
            'remark' => $this->remark,
            'menuIds' => $this->menuIds,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * TenantPackageSimpleRespVO。
     *
     * @return array{id: int, name: string}
     */
    public function toSimpleRespVO(): array
    {
        return ['id' => $this->id, 'name' => $this->name];
    }
}
