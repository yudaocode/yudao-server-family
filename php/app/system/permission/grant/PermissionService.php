<?php

declare(strict_types=1);

namespace app\system\permission\grant;

use app\framework\common\enums\CommonStatus;
use app\framework\datapermission\DeptDataPermission;
use app\framework\db\JsonLongSet;
use app\framework\db\Transactions;
use app\framework\tenant\TenantScope;
use app\framework\web\binding\LongList;
use app\system\dept\DeptService;
use app\system\enums\DataScope;
use app\system\enums\RoleCode;
use app\system\permission\menu\MenuDO;
use app\system\permission\role\RoleDO;
use app\system\user\AdminUserService;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

/**
 * 权限判定与登录用户的菜单（Java PermissionServiceImpl、RoleServiceImpl、MenuServiceImpl 中登录用到的部分）。
 *
 * 与 Java 的差异：Java 用 Spring Cache（user_role_ids、role、permission_menu_ids、menu_role_ids）缓存 1 小时；
 * 首版每次查库，角色与授权变更提交后立即生效。
 */
final class PermissionService
{
    /** TenantDO.PACKAGE_ID_SYSTEM：系统租户的套餐编号。 */
    public const int PACKAGE_ID_SYSTEM = 0;

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly PermissionRepository $repository,
        private readonly AdminUserService $users,
        private readonly DeptService $depts,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * PermissionServiceImpl#getDeptDataPermission（@DataPermission(enable = false)）：没有启用角色时只能看自己；逐个角色
     * 合并五种数据范围。用户的部门编号惰性查询一次，用户不存在时与 Java 一样按系统异常（getUser(userId).getDeptId() NPE）。
     */
    public function getDeptDataPermission(TenantScope $scope, int $userId): DeptDataPermission
    {
        $roles = $this->getEnableUserRoleList($scope, $userId);
        if ($roles === []) {
            return new DeptDataPermission(self: true);
        }
        $all = false;
        $self = false;
        $deptIds = [];
        $loaded = false;
        $userDeptId = null;
        $deptIdOf = function () use ($scope, $userId, &$loaded, &$userDeptId): ?int {
            if (!$loaded) {
                $user = $this->users->getUser($scope, $userId);
                if ($user === null) {
                    throw new \RuntimeException('计算数据权限时用户不存在（Java getUser(userId).getDeptId() NPE）');
                }
                $userDeptId = $user->deptId;
                $loaded = true;
            }

            return $userDeptId;
        };
        foreach ($roles as $role) {
            if ($role->dataScope === null) {
                continue;
            }
            switch ($role->dataScope) {
                case DataScope::ALL:
                    $all = true;
                    break;
                case DataScope::DEPT_CUSTOM:
                    array_push($deptIds, ...($role->dataScopeDeptIds ?? []));
                    $deptId = $deptIdOf();
                    if ($deptId !== null) {
                        $deptIds[] = $deptId;
                    }
                    break;
                case DataScope::DEPT_ONLY:
                    $deptId = $deptIdOf();
                    if ($deptId !== null) {
                        $deptIds[] = $deptId;
                    }
                    break;
                case DataScope::DEPT_AND_CHILD:
                    $deptId = $deptIdOf();
                    if ($deptId === null) {
                        break;
                    }
                    array_push($deptIds, ...$this->depts->getChildDeptIdList($scope, $deptId));
                    $deptIds[] = $deptId;
                    break;
                case DataScope::SELF:
                    $self = true;
                    break;
                default:
                    $this->logger->error('无法处理的角色数据范围', ['userId' => $userId, 'roleId' => $role->id, 'dataScope' => $role->dataScope]);
            }
        }

        return new DeptDataPermission($all, $self, JsonLongSet::hashSetOrder($deptIds));
    }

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
     * PermissionServiceImpl#hasAnyRoles：用户的启用角色里有任一角色标识。
     */
    public function hasAnyRoles(TenantScope $scope, int $userId, string ...$codes): bool
    {
        if ($codes === []) {
            return true;
        }
        foreach ($this->getEnableUserRoleList($scope, $userId) as $role) {
            if (in_array($role->code, $codes, true)) {
                return true;
            }
        }

        return false;
    }

    /**
     * TenantServiceImpl#handleTenantMenu 的菜单范围：系统租户（套餐编号 0）为全部菜单，其它租户为套餐的菜单。租户或
     * 套餐不存在时 Java 抛 NPE，这里按系统异常。lock 时对租户行、套餐行加共享锁（同 Go 的一致性增强）。套餐菜单的 null
     * 成员（历史数据）照留。
     *
     * @return list<int|null>
     */
    public function getTenantMenuIds(ConnectionInterface $conn, TenantScope $scope, bool $lock = false): array
    {
        $tenantId = $scope->id();
        if ($tenantId === null) {
            throw new \RuntimeException('没有租户上下文（TenantContextHolder.getRequiredTenantId）');
        }
        $packageId = $this->repository->selectTenantPackageId($conn, $tenantId, $lock);
        if ($packageId === null) {
            throw new \RuntimeException('当前租户不存在');
        }
        if ($packageId === self::PACKAGE_ID_SYSTEM) {
            return $this->repository->selectAllMenuIds($conn);
        }

        return $this->repository->selectPackageMenuIds($conn, $packageId, $lock) ?? throw new \RuntimeException('租户套餐不存在');
    }

    /**
     * PermissionController#assignRoleMenu + PermissionServiceImpl#assignRoleMenu：按当前租户的菜单范围过滤后授权（系统
     * 租户过滤掉不存在的菜单），不校验角色是否存在。menuIds 显式传 null 时 Java 在 removeIf 上 NPE（系统异常）。null
     * 成员：套餐菜单里没有 null 时过滤掉；有 null 时（历史数据）留下，插入 menu_id 为 NULL 的行失败、整体回滚，这里不写库
     * 按系统异常（共用 E2E HistoricalNullSetTest#test_package_menu_ids_with_null）。
     *
     * 一致性（同 Go 增强，Java 在事务外过滤）：READ COMMITTED 事务里先对租户行、套餐行加共享锁再读菜单范围，然后写角色
     * 菜单；与套餐改菜单、租户换套餐的写锁串行。
     */
    public function assignRoleMenuInTenant(TenantScope $scope, ?int $operator, int $roleId, ?LongList $menuIds): void
    {
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($scope, $operator, $roleId, $menuIds): void {
            $allowed = $this->getTenantMenuIds($conn, $scope, true);
            if ($menuIds === null) {
                throw new \RuntimeException('menuIds 为 null（removeIf NPE）');
            }
            if ($menuIds->hasNull() && in_array(null, $allowed, true)) {
                throw new \RuntimeException("Column 'menu_id' cannot be null（授权的菜单含 null，套餐菜单也含 null）");
            }
            $filtered = array_values(array_filter($menuIds->values, static fn(int $id): bool => in_array($id, $allowed, true)));
            $this->assignRoleMenu($conn, $scope, $operator, $roleId, $filtered);
        }, Transactions::READ_COMMITTED);
    }

    /**
     * PermissionServiceImpl#assignRoleMenu：在调用方事务里按差集新增、删除角色的菜单授权（CollUtil.subtract，Java
     * HashSet 遍历顺序）。
     *
     * @param list<int> $menuIds
     */
    public function assignRoleMenu(ConnectionInterface $conn, TenantScope $scope, ?int $operator, int $roleId, array $menuIds): void
    {
        $current = JsonLongSet::hashSetOrder($this->repository->selectMenuIdsByRoleIds($conn, $scope, [$roleId]));
        $wanted = JsonLongSet::hashSetOrder($menuIds);
        $this->repository->insertRoleMenus($conn, $scope, $roleId, array_values(array_diff($wanted, $current)), $operator);
        $this->repository->deleteRoleMenus($conn, $scope, $roleId, array_values(array_diff($current, $wanted)));
    }

    /**
     * PermissionController#assignUserRole → PermissionServiceImpl#assignUserRole（@DSTransactional）。roleIds 含 null
     * 成员时 Java 插入 role_id 为 NULL 的行失败、整体回滚，这里不写库直接按系统异常。
     */
    public function assignAdminUserRole(TenantScope $scope, ?int $operator, int $userId, LongList $roleIds): void
    {
        if ($roleIds->hasNull()) {
            throw new \RuntimeException('分配用户角色的 roleIds 含 null（role_id 不能为空）');
        }
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($scope, $operator, $userId, $roleIds): void {
            $this->assignUserRole($conn, $scope, $operator, $userId, $roleIds->values);
        });
    }

    /**
     * PermissionServiceImpl#assignUserRole：在调用方事务里按差集新增、删除用户的角色；不校验用户与角色是否存在。
     *
     * @param list<int> $roleIds
     */
    public function assignUserRole(ConnectionInterface $conn, TenantScope $scope, ?int $operator, int $userId, array $roleIds): void
    {
        $current = JsonLongSet::hashSetOrder($this->repository->selectUserRoleIds($conn, $scope, $userId));
        $wanted = JsonLongSet::hashSetOrder($roleIds);
        $this->repository->insertUserRoles($conn, $scope, $userId, array_values(array_diff($wanted, $current)), $operator);
        $this->repository->deleteUserRoles($conn, $scope, $userId, array_values(array_diff($current, $wanted)));
    }

    /**
     * PermissionServiceImpl#getRoleMenuListByRoleId(roleId)：角色是超级管理员（不看状态）时为全部菜单。
     *
     * @return list<int>
     */
    public function getRoleMenuIds(TenantScope $scope, int $roleId): array
    {
        $role = $this->repository->selectRoleById($this->conn, $scope, $roleId);
        if ($role !== null && $role->code === RoleCode::SUPER_ADMIN) {
            return JsonLongSet::hashSetOrder($this->repository->selectAllMenuIds($this->conn));
        }

        return JsonLongSet::hashSetOrder($this->repository->selectMenuIdsByRoleIds($this->conn, $scope, [$roleId]));
    }

    /**
     * PermissionServiceImpl#getUserRoleIdListByUserId（Java HashSet 遍历顺序，供接口返回）。
     *
     * @return list<int>
     */
    public function getUserRoleIds(TenantScope $scope, int $userId, ?ConnectionInterface $conn = null): array
    {
        return JsonLongSet::hashSetOrder($this->repository->selectUserRoleIds($conn ?? $this->conn, $scope, $userId));
    }

    /**
     * PermissionServiceImpl#processRoleDeleted：删除角色的用户授权与菜单授权。
     */
    public function processRoleDeleted(ConnectionInterface $conn, TenantScope $scope, int $roleId): void
    {
        $this->repository->deleteUserRolesByRoleId($conn, $scope, $roleId);
        $this->repository->deleteRoleMenusByRoleId($conn, $scope, $roleId);
    }

    /**
     * PermissionServiceImpl#processMenuDeleted：system_role_menu 带租户，只删除当前租户的授权（与 Java 一致）。
     */
    public function processMenuDeleted(ConnectionInterface $conn, TenantScope $scope, int $menuId): void
    {
        $this->repository->deleteRoleMenusByMenuId($conn, $scope, $menuId);
    }

    /**
     * PermissionServiceImpl#processUserDeleted。
     */
    public function processUserDeleted(ConnectionInterface $conn, TenantScope $scope, int $userId): void
    {
        $this->repository->deleteUserRoles($conn, $scope, $userId, null);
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
        return array_values(array_filter($roles, static fn(RoleDO $role): bool => $role->status === CommonStatus::ENABLE));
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
            if ($menu->status === CommonStatus::DISABLE || $depth > count($byId)) {
                $result = true;
            } elseif ($menu->parentId === MenuDO::ID_ROOT) {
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
            if ($role->code === RoleCode::SUPER_ADMIN) {
                return true;
            }
        }

        return false;
    }
}
