<?php

declare(strict_types=1);

namespace app\system\permission;

use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * 角色、菜单、用户角色、角色菜单的查询。system_menu 是 @TenantIgnore 的 MenuDO（没有 tenant_id 列），
 * 其余三张表带租户。
 */
final class PermissionRepository
{
    private const string USER_ROLE = 'system_user_role';
    private const string ROLE = 'system_role';
    private const string ROLE_MENU = 'system_role_menu';
    private const string MENU = 'system_menu';

    /**
     * UserRoleMapper#selectListByUserId。
     *
     * @return list<int>
     */
    public function selectUserRoleIds(ConnectionInterface $conn, TenantScope $scope, int $userId): array
    {
        $query = Db::notDeleted($scope->table($conn, self::USER_ROLE), self::USER_ROLE);

        return self::ints($query->where('user_id', '=', $userId)->order('id')->column('role_id'));
    }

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
        $query = Db::notDeleted($scope->table($conn, self::ROLE), self::ROLE);

        return array_values(array_map(
            static fn(array $row): RoleDO => RoleDO::fromRow($row),
            $query->whereIn('id', $ids)->order('id')->select()->toArray(),
        ));
    }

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
        $query = Db::notDeleted($scope->table($conn, self::ROLE_MENU), self::ROLE_MENU);

        return self::ints($query->whereIn('role_id', $roleIds)->order('id')->column('menu_id'));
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
        $query = Db::notDeleted($scope->table($conn, self::ROLE_MENU), self::ROLE_MENU);

        return $query->whereIn('role_id', $roleIds)->whereIn('menu_id', $menuIds)->limit(1)->column('id') !== [];
    }

    private function menuQuery(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::MENU), self::MENU);
    }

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
            foreach ($this->menuQuery($conn)->whereIn('id', $chunk)->order('id')->select()->toArray() as $row) {
                $result[] = MenuDO::fromRow($row);
            }
        }

        return $result;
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
