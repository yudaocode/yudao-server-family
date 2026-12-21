<?php

declare(strict_types=1);

namespace app\system\permission\grant;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\db\JsonLongSet;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use app\system\permission\menu\MenuDO;
use app\system\permission\role\RoleDO;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * 角色、菜单、用户角色、角色菜单的查询。system_menu 是 @TenantIgnore 的 MenuDO（没有 tenant_id 列），
 * 其余三张表带租户。
 *
 * 逻辑删除：Java deleteById / deleteByIds（角色、菜单）按 updateFill 补 update_time、updater（markDeletedBy）；
 * delete(wrapper)（角色菜单、用户角色）只改 deleted（markDeleted），同 Go 实测。
 */
final class PermissionRepository
{
    private const string USER_ROLE = 'system_user_role';
    private const string ROLE = 'system_role';
    private const string ROLE_MENU = 'system_role_menu';
    private const string MENU = 'system_menu';
    private const string TENANT = 'system_tenant';
    private const string TENANT_PACKAGE = 'system_tenant_package';

    public function __construct(private readonly YudaoConfig $config) {}

    // ---------- 用户角色 ----------

    /**
     * UserRoleMapper#selectListByUserId。
     *
     * @return list<int>
     */
    public function selectUserRoleIds(ConnectionInterface $conn, TenantScope $scope, int $userId): array
    {
        return self::ints($this->userRoleQuery($conn, $scope)->where('user_id', '=', $userId)->order('id')->column('role_id'));
    }

    /**
     * UserRoleMapper#selectListByRoleIds（单个角色）。
     *
     * @return list<int>
     */
    public function selectUserIdsByRoleId(ConnectionInterface $conn, TenantScope $scope, int $roleId): array
    {
        return self::ints($this->userRoleQuery($conn, $scope)->where('role_id', '=', $roleId)->order('id')->column('user_id'));
    }

    /**
     * @param list<int> $roleIds
     */
    public function insertUserRoles(ConnectionInterface $conn, TenantScope $scope, int $userId, array $roleIds, ?int $operator): void
    {
        foreach ($roleIds as $roleId) {
            Db::insertRow($conn, self::USER_ROLE, ['user_id' => $userId, 'role_id' => $roleId, 'tenant_id' => $scope->insertId()], $operator, $this->config->now());
        }
    }

    /**
     * UserRoleMapper#deleteListByUserIdAndRoleIdIds；roleIds 为 null 时删除该用户的全部角色（deleteListByUserId）。
     *
     * @param list<int>|null $roleIds
     */
    public function deleteUserRoles(ConnectionInterface $conn, TenantScope $scope, int $userId, ?array $roleIds): void
    {
        if ($roleIds === []) {
            return;
        }
        $query = $this->userRoleQuery($conn, $scope)->where('user_id', '=', $userId);
        if ($roleIds !== null) {
            $query->whereIn('role_id', $roleIds);
        }
        Db::markDeleted($query, self::USER_ROLE);
    }

    public function deleteUserRolesByRoleId(ConnectionInterface $conn, TenantScope $scope, int $roleId): void
    {
        Db::markDeleted($this->userRoleQuery($conn, $scope)->where('role_id', '=', $roleId), self::USER_ROLE);
    }

    // ---------- 角色 ----------

    /**
     * RoleMapper#selectByIds。
     *
     * @param list<int> $ids
     * @return list<RoleDO>
     */
    public function selectRolesByIds(ConnectionInterface $conn, TenantScope $scope, array $ids): array
    {
        if ($ids === []) {
            return [];
        }

        return $this->roles($this->roleQuery($conn, $scope)->whereIn('id', $ids)->order('id'));
    }

    public function selectRoleById(ConnectionInterface $conn, TenantScope $scope, int $id): ?RoleDO
    {
        return $this->roles($this->roleQuery($conn, $scope)->where('id', '=', $id)->limit(1))[0] ?? null;
    }

    public function selectRoleByColumn(ConnectionInterface $conn, TenantScope $scope, string $column, string $value): ?RoleDO
    {
        return $this->roles($this->roleQuery($conn, $scope)->where($column, '=', $value)->order('id')->limit(1))[0] ?? null;
    }

    /**
     * RoleMapper#selectList()：租户内全部角色，按编号。
     *
     * @return list<RoleDO>
     */
    public function selectRoleList(ConnectionInterface $conn, TenantScope $scope): array
    {
        return $this->roles($this->roleQuery($conn, $scope)->order('id'));
    }

    /**
     * RoleMapper#selectListByStatus（按编号读出，调用方再按 sort 稳定排序）。
     *
     * @return list<RoleDO>
     */
    public function selectRolesByStatus(ConnectionInterface $conn, TenantScope $scope, int $status): array
    {
        return $this->roles($this->roleQuery($conn, $scope)->where('status', '=', $status)->order('id'));
    }

    /**
     * RoleMapper#selectPage：name、code 模糊，status 精确，创建时间区间，按 sort 升序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<RoleDO>}
     */
    public function selectRolePage(ConnectionInterface $conn, TenantScope $scope, PageParam $page, ?string $name, ?string $code, ?int $status, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $scope, $name, $code, $status, $createTime): BaseQuery {
            $query = Db::likeIfPresent($this->roleQuery($conn, $scope), 'name', $name);
            $query = Db::likeIfPresent($query, 'code', $code);
            $query = Db::eqIfPresent($query, 'status', $status);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        }, ['sort' => 'asc', 'id' => 'asc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): RoleDO => RoleDO::fromRow($row, $zone), $rows)];
    }

    /**
     * @param array<string, mixed> $row
     */
    public function insertRole(ConnectionInterface $conn, TenantScope $scope, array $row, ?int $operator): int
    {
        $row['tenant_id'] = $scope->insertId();

        return Db::insertRow($conn, self::ROLE, $row, $operator, $this->config->now());
    }

    /**
     * @param array<string, mixed> $values
     */
    public function updateRole(ConnectionInterface $conn, TenantScope $scope, int $id, array $values, ?int $operator): int
    {
        return Db::updateRow($this->roleQuery($conn, $scope)->where('id', '=', $id), $values, $operator, $this->config->now());
    }

    /**
     * @param list<int> $ids
     */
    public function deleteRolesByIds(ConnectionInterface $conn, TenantScope $scope, array $ids, ?int $operator): void
    {
        if ($ids !== []) {
            Db::markDeletedBy($this->roleQuery($conn, $scope)->whereIn('id', $ids), self::ROLE, $operator, $this->config->now());
        }
    }

    // ---------- 角色菜单 ----------

    /**
     * RoleMenuMapper#selectListByRoleId。
     *
     * @param list<int> $roleIds
     * @return list<int>
     */
    public function selectMenuIdsByRoleIds(ConnectionInterface $conn, TenantScope $scope, array $roleIds): array
    {
        if ($roleIds === []) {
            return [];
        }

        return self::ints($this->roleMenuQuery($conn, $scope)->whereIn('role_id', $roleIds)->order('id')->column('menu_id'));
    }

    /**
     * 角色是否被授予了任一菜单。
     *
     * @param list<int> $roleIds
     * @param list<int> $menuIds
     */
    public function existsRoleMenu(ConnectionInterface $conn, TenantScope $scope, array $roleIds, array $menuIds): bool
    {
        if ($roleIds === [] || $menuIds === []) {
            return false;
        }

        return $this->roleMenuQuery($conn, $scope)->whereIn('role_id', $roleIds)->whereIn('menu_id', $menuIds)->limit(1)->column('id') !== [];
    }

    /**
     * @param list<int> $menuIds
     */
    public function insertRoleMenus(ConnectionInterface $conn, TenantScope $scope, int $roleId, array $menuIds, ?int $operator): void
    {
        foreach ($menuIds as $menuId) {
            Db::insertRow($conn, self::ROLE_MENU, ['role_id' => $roleId, 'menu_id' => $menuId, 'tenant_id' => $scope->insertId()], $operator, $this->config->now());
        }
    }

    /**
     * RoleMenuMapper#deleteListByRoleIdAndMenuIds。
     *
     * @param list<int> $menuIds
     */
    public function deleteRoleMenus(ConnectionInterface $conn, TenantScope $scope, int $roleId, array $menuIds): void
    {
        if ($menuIds !== []) {
            Db::markDeleted($this->roleMenuQuery($conn, $scope)->where('role_id', '=', $roleId)->whereIn('menu_id', $menuIds), self::ROLE_MENU);
        }
    }

    public function deleteRoleMenusByRoleId(ConnectionInterface $conn, TenantScope $scope, int $roleId): void
    {
        Db::markDeleted($this->roleMenuQuery($conn, $scope)->where('role_id', '=', $roleId), self::ROLE_MENU);
    }

    public function deleteRoleMenusByMenuId(ConnectionInterface $conn, TenantScope $scope, int $menuId): void
    {
        Db::markDeleted($this->roleMenuQuery($conn, $scope)->where('menu_id', '=', $menuId), self::ROLE_MENU);
    }

    // ---------- 菜单 ----------

    /**
     * MenuMapper#selectList()。
     *
     * @return list<int>
     */
    public function selectAllMenuIds(ConnectionInterface $conn): array
    {
        return self::ints($this->menuQuery($conn)->order('id')->column('id'));
    }

    /**
     * MenuMapper#selectListByPermission。
     *
     * @return list<int>
     */
    public function selectMenuIdsByPermission(ConnectionInterface $conn, string $permission): array
    {
        return self::ints($this->menuQuery($conn)->where('permission', '=', $permission)->order('id')->column('id'));
    }

    /**
     * MenuMapper#selectByIds，按主键升序，每批 1000 个。
     *
     * @param list<int> $ids
     * @return list<MenuDO>
     */
    public function selectMenusByIds(ConnectionInterface $conn, array $ids): array
    {
        $result = [];
        foreach (array_chunk($ids, 1000) as $chunk) {
            array_push($result, ...$this->menus($this->menuQuery($conn)->whereIn('id', $chunk)->order('id')));
        }

        return $result;
    }

    public function selectMenuById(ConnectionInterface $conn, int $id): ?MenuDO
    {
        return $this->menus($this->menuQuery($conn)->where('id', '=', $id)->limit(1))[0] ?? null;
    }

    public function selectMenuByParentIdAndName(ConnectionInterface $conn, int $parentId, string $name): ?MenuDO
    {
        return $this->menus($this->menuQuery($conn)->where('parent_id', '=', $parentId)->where('name', '=', $name)->order('id')->limit(1))[0] ?? null;
    }

    public function selectMenuByComponentName(ConnectionInterface $conn, string $componentName): ?MenuDO
    {
        return $this->menus($this->menuQuery($conn)->where('component_name', '=', $componentName)->order('id')->limit(1))[0] ?? null;
    }

    public function selectMenuCountByParentId(ConnectionInterface $conn, int $parentId): int
    {
        return (int) $this->menuQuery($conn)->where('parent_id', '=', $parentId)->count();
    }

    /**
     * MenuMapper#selectList(MenuListReqVO)：name 模糊，status 精确。
     *
     * @return list<MenuDO>
     */
    public function selectMenuList(ConnectionInterface $conn, ?string $name, ?int $status): array
    {
        $query = Db::likeIfPresent($this->menuQuery($conn), 'name', $name);

        return $this->menus(Db::eqIfPresent($query, 'status', $status)->order('id'));
    }

    /**
     * @param array<string, mixed> $row
     */
    public function insertMenu(ConnectionInterface $conn, array $row, ?int $operator): int
    {
        return Db::insertRow($conn, self::MENU, $row, $operator, $this->config->now());
    }

    /**
     * @param array<string, mixed> $values
     */
    public function updateMenu(ConnectionInterface $conn, int $id, array $values, ?int $operator): int
    {
        return Db::updateRow($this->menuQuery($conn)->where('id', '=', $id), $values, $operator, $this->config->now());
    }

    /**
     * @param list<int> $ids
     */
    public function deleteMenusByIds(ConnectionInterface $conn, array $ids, ?int $operator): void
    {
        if ($ids !== []) {
            Db::markDeletedBy($this->menuQuery($conn)->whereIn('id', $ids), self::MENU, $operator, $this->config->now());
        }
    }

    // ---------- 租户的菜单范围 ----------

    /**
     * 租户的套餐编号，租户不存在为 null。lock 时加共享锁，与租户换套餐、套餐改菜单的写锁串行。
     */
    public function selectTenantPackageId(ConnectionInterface $conn, int $tenantId, bool $lock): ?int
    {
        $query = Db::notDeleted(Db::table($conn, self::TENANT), self::TENANT)->where('id', '=', $tenantId)->limit(1);
        $ids = ($lock ? $query->lock(Db::sharedLock($conn)) : $query)->column('package_id');

        return $ids === [] ? null : (int) $ids[0];
    }

    /**
     * 套餐的菜单编号（`Set<Long>` JSON 列，null 成员照留），套餐不存在为 null。
     *
     * @return list<int|null>|null
     */
    public function selectPackageMenuIds(ConnectionInterface $conn, int $packageId, bool $lock): ?array
    {
        $query = Db::notDeleted(Db::table($conn, self::TENANT_PACKAGE), self::TENANT_PACKAGE)->where('id', '=', $packageId)->limit(1);
        $rows = ($lock ? $query->lock(Db::sharedLock($conn)) : $query)->column('menu_ids');
        if ($rows === []) {
            return null;
        }

        return JsonLongSet::decodeKeepNull($rows[0] === null ? null : (string) $rows[0]) ?? [];
    }

    private function userRoleQuery(ConnectionInterface $conn, TenantScope $scope): BaseQuery
    {
        return Db::notDeleted($scope->table($conn, self::USER_ROLE), self::USER_ROLE);
    }

    private function roleQuery(ConnectionInterface $conn, TenantScope $scope): BaseQuery
    {
        return Db::notDeleted($scope->table($conn, self::ROLE), self::ROLE);
    }

    private function roleMenuQuery(ConnectionInterface $conn, TenantScope $scope): BaseQuery
    {
        return Db::notDeleted($scope->table($conn, self::ROLE_MENU), self::ROLE_MENU);
    }

    private function menuQuery(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::MENU), self::MENU);
    }

    /**
     * @return list<RoleDO>
     */
    private function roles(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): RoleDO => RoleDO::fromRow($row, $zone), $query->select()->toArray()));
    }

    /**
     * @return list<MenuDO>
     */
    private function menus(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): MenuDO => MenuDO::fromRow($row, $zone), $query->select()->toArray()));
    }

    /**
     * @param array<mixed> $values
     * @return list<int>
     */
    private static function ints(array $values): array
    {
        return array_values(array_map('intval', $values));
    }
}
