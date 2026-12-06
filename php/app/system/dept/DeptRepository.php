<?php

declare(strict_types=1);

namespace app\system\dept;

use app\framework\config\YudaoConfig;
use app\framework\datapermission\DataPermissionScope;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_dept 带 tenant_id，并受部门数据权限（id 列）约束：查询、计数、更新与删除都加两种条件（DeptMapper）。
 */
final class DeptRepository
{
    public const string TABLE = 'system_dept';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn, TenantScope $tenant, DataPermissionScope $data): BaseQuery
    {
        return $data->dept(Db::notDeleted($tenant->table($conn, self::TABLE), self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, TenantScope $tenant, DataPermissionScope $data, int $id): ?DeptDO
    {
        return $this->first($this->query($conn, $tenant, $data)->where('id', '=', $id));
    }

    /**
     * @param list<int> $ids
     * @return list<DeptDO>
     */
    public function selectByIds(ConnectionInterface $conn, TenantScope $tenant, DataPermissionScope $data, array $ids): array
    {
        if ($ids === []) {
            return [];
        }

        return $this->rows($this->query($conn, $tenant, $data)->whereIn('id', $ids)->order('id'));
    }

    /**
     * DeptMapper#selectList(DeptListReqVO)：MyBatis 不排序，这里按主键取出后由 Service 按 sort 稳定排序。
     *
     * @return list<DeptDO>
     */
    public function selectList(ConnectionInterface $conn, TenantScope $tenant, DataPermissionScope $data, ?string $name, ?int $status): array
    {
        $query = Db::likeIfPresent($this->query($conn, $tenant, $data), 'name', $name);

        return $this->rows(Db::eqIfPresent($query, 'status', $status)->order('id'));
    }

    /**
     * DeptMapper#selectByParentIdAndName（selectOne 多于一行时 Java 报错，这里取第一行）。
     */
    public function selectByParentIdAndName(ConnectionInterface $conn, TenantScope $tenant, DataPermissionScope $data, int $parentId, string $name): ?DeptDO
    {
        return $this->first($this->query($conn, $tenant, $data)->where('parent_id', '=', $parentId)->where('name', '=', $name));
    }

    public function selectCountByParentId(ConnectionInterface $conn, TenantScope $tenant, DataPermissionScope $data, int $parentId): int
    {
        return (int) $this->query($conn, $tenant, $data)->where('parent_id', '=', $parentId)->count();
    }

    /**
     * @param list<int> $parentIds
     * @return list<DeptDO>
     */
    public function selectListByParentIds(ConnectionInterface $conn, TenantScope $tenant, DataPermissionScope $data, array $parentIds): array
    {
        if ($parentIds === []) {
            return [];
        }

        return $this->rows($this->query($conn, $tenant, $data)->whereIn('parent_id', $parentIds)->order('id'));
    }

    /**
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, TenantScope $tenant, array $row, ?int $operator): int
    {
        $row['tenant_id'] = $tenant->insertId();

        return Db::insertRow($conn, self::TABLE, $row, $operator, $this->config->now());
    }

    /**
     * @param array<string, mixed> $values
     */
    public function updateById(ConnectionInterface $conn, TenantScope $tenant, DataPermissionScope $data, int $id, array $values, ?int $operator): int
    {
        return Db::updateRow($this->query($conn, $tenant, $data)->where('id', '=', $id), $values, $operator, $this->config->now());
    }

    /**
     * @param list<int> $ids
     */
    public function deleteByIds(ConnectionInterface $conn, TenantScope $tenant, DataPermissionScope $data, array $ids, ?int $operator): int
    {
        if ($ids === []) {
            return 0;
        }

        return Db::markDeletedBy($this->query($conn, $tenant, $data)->whereIn('id', $ids), self::TABLE, $operator, $this->config->now());
    }

    private function first(BaseQuery $query): ?DeptDO
    {
        $row = $query->order('id')->limit(1)->find();

        return $row === null ? null : DeptDO::fromRow($row, $this->config->zone());
    }

    /**
     * @return list<DeptDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): DeptDO => DeptDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
