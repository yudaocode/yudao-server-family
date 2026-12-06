<?php

declare(strict_types=1);

namespace app\system\permission;

use app\framework\tenant\TenantScope;
use app\system\Enums;
use think\db\ConnectionInterface;

/**
 * 权限判定与登录用户的菜单（Java PermissionServiceImpl、RoleServiceImpl、MenuServiceImpl 中登录用到的部分）。
 *
 * 与 Java 的差异：Java 用 Spring Cache（user_role_ids、role、permission_menu_ids、menu_role_ids）缓存 1 小时；
 * 首版每次查库，角色与授权变更提交后立即生效。
 */
final class PermissionService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly PermissionRepository $repository,
    ) {}

    /**
     * PermissionServiceImpl#getUserRoleIdListByUserId（去重，保持首次出现的顺序）。
     *
     * @return list<int>
     */
    public function getUserRoleIdListByUserId(TenantScope $scope, int $userId): array
    {
        return array_values(array_unique($this->repository->selectUserRoleIds($this->conn, $scope, $userId)));
    }

    /**
     * @param list<int> $ids
     * @return list<RoleDO>
     */
    public function getRoleList(TenantScope $scope, array $ids): array
    {
        return $this->repository->selectRolesByIds($this->conn, $scope, $ids);
    }

    /**
     * 用户的启用角色（getEnableUserRoleListByUserIdFromCache）。
     *
     * @return list<RoleDO>
     */
    public function getEnableUserRoleList(TenantScope $scope, int $userId): array
    {
        return self::enableRoles($this->getRoleList($scope, $this->getUserRoleIdListByUserId($scope, $userId)));
    }

    /**
     * PermissionServiceImpl#hasAnyPermissions：权限为空时通过；没有启用角色时拒绝；任一权限对应的菜单授予了用户任一
     * 角色时通过；否则看是否有超级管理员角色。不看菜单状态（与 Java 一致）。
     *
     * @param list<string> $permissions
     */
    public function hasAnyPermissions(TenantScope $scope, int $userId, array $permissions): bool
    {
        if ($permissions === []) {
            return true;
        }
        $roles = $this->getEnableUserRoleList($scope, $userId);
        if ($roles === []) {
            return false;
        }
        $roleIds = array_map(static fn(RoleDO $role): int => $role->id, $roles);
        foreach ($permissions as $permission) {
            $menuIds = $this->repository->selectMenuIdsByPermission($this->conn, $permission);
            if ($this->repository->existsRoleMenu($this->conn, $scope, $roleIds, $menuIds)) {
                return true;
            }
        }

        return self::hasAnySuperAdmin($roles);
    }

    /**
     * PermissionServiceImpl#getRoleMenuListByRoleId：超级管理员取全部菜单，否则取角色授予的菜单。
     *
     * @param list<RoleDO> $roles
     * @return list<int>
     */
    public function getRoleMenuListByRoleId(TenantScope $scope, array $roles): array
    {
        if ($roles === []) {
            return [];
        }
        if (self::hasAnySuperAdmin($roles)) {
            return $this->repository->selectAllMenuIds($this->conn);
        }
        $roleIds = array_map(static fn(RoleDO $role): int => $role->id, $roles);

        return array_values(array_unique($this->repository->selectMenuIdsByRoleIds($this->conn, $scope, $roleIds)));
    }

    /**
     * MenuServiceImpl#getMenuList(ids)。
     *
     * @param list<int> $ids
     * @return list<MenuDO>
     */
    public function getMenuList(array $ids): array
    {
        return $ids === [] ? [] : $this->repository->selectMenusByIds($this->conn, $ids);
    }

    /**
     * @param list<RoleDO> $roles
     * @return list<RoleDO>
     */
    public static function enableRoles(array $roles): array
    {
        return array_values(array_filter($roles, static fn(RoleDO $role): bool => $role->status === Enums::STATUS_ENABLE));
    }

    /**
     * MenuServiceImpl#filterDisableMenus：剔除自身禁用、父菜单不在列表中或父菜单被剔除的菜单。
     *
     * @param list<MenuDO> $menus
     * @return list<MenuDO>
     */
    public static function filterDisableMenus(array $menus): array
    {
        $byId = [];
        foreach ($menus as $menu) {
            $byId[$menu->id] = $menu;
        }
        $cache = [];
        $disabled = static function (MenuDO $menu, int $depth) use (&$disabled, &$cache, $byId): bool {
            if (isset($cache[$menu->id])) {
                return $cache[$menu->id];
            }
            if ($menu->status === Enums::STATUS_DISABLE || $depth > count($byId)) {
                $result = true;
            } elseif ($menu->parentId === Enums::MENU_ID_ROOT) {
                $result = false;
            } else {
                $parent = $byId[$menu->parentId] ?? null;
                $result = $parent === null || $disabled($parent, $depth + 1);
            }

            return $cache[$menu->id] = $result;
        };

        return array_values(array_filter($menus, static fn(MenuDO $menu): bool => !$disabled($menu, 0)));
    }

    /**
     * @param list<RoleDO> $roles
     */
    private static function hasAnySuperAdmin(array $roles): bool
    {
        foreach ($roles as $role) {
            if ($role->code === Enums::ROLE_CODE_SUPER_ADMIN) {
                return true;
            }
        }

        return false;
    }
}
