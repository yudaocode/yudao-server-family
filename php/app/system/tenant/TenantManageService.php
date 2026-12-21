<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\datapermission\DataPermissionScope;
use app\framework\db\Db;
use app\framework\db\JsonLongSet;
use app\framework\db\Transactions;
use app\framework\operatelog\OperateLogRequest;
use app\framework\operatelog\OperateLogs;
use app\framework\operatelog\OperateLogWriter;
use app\framework\tenant\TenantScope;
use app\framework\web\binding\LongList;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use app\system\enums\RoleCode;
use app\system\enums\RoleType;
use app\system\permission\grant\PermissionRepository;
use app\system\permission\grant\PermissionService;
use app\system\permission\role\RoleSaveReqVO;
use app\system\permission\role\RoleService;
use app\system\user\AdminUserManageService;
use app\system\user\UserSaveReqVO;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

/**
 * 租户与租户套餐管理（Java TenantServiceImpl、TenantPackageServiceImpl 的管理部分）。两张表都是 @TenantIgnore。
 *
 * 一致性（同 Go 增强，Java 默认隔离级别且不加锁）：
 * - 创建租户在事务里对套餐行加共享锁后读菜单；
 * - 修改租户为 READ COMMITTED：先锁租户行（FOR UPDATE），再按编号升序对原套餐、新套餐行加共享锁；
 * - 修改套餐为 READ COMMITTED：先锁套餐行（FOR UPDATE），再按 package_id 枚举租户并调整角色菜单；
 * - 删除套餐（单删、批删）为 READ COMMITTED：先按编号升序锁套餐行（FOR UPDATE），再计数引用的租户；正在创建租户、
 *   把租户换到该套餐的事务持有共享锁，删除等它提交后计数到这个租户，报「使用中」（Java 先计数后删除，没有这一保证）；
 * 与角色菜单分配（PermissionService#assignRoleMenuInTenant 的共享锁）互相串行，等锁后读到对方已提交的授权。
 */
final class TenantManageService
{
    private const string ROLE_NAME_TENANT_ADMIN = '租户管理员';
    private const string CREATE_IGNORE = 'TenantServiceImpl#createTenant @DataPermission(enable = false)';

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly TenantRepository $tenants,
        private readonly TenantPackageRepository $packages,
        private readonly RoleService $roles,
        private readonly PermissionService $permissions,
        private readonly PermissionRepository $permissionRepository,
        private readonly AdminUserManageService $users,
        private readonly YudaoConfig $config,
        private readonly OperateLogWriter $logs,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * TenantServiceImpl#createTenant（@DSTransactional + @DataPermission(enable = false)）：一个事务里插入租户，在新租户里
     * 创建租户管理员角色（授予套餐菜单）与管理员账号并授角色，最后回写联系人；任一步失败全部回滚。提交后在新租户下写
     * 「创建角色」「创建用户」操作日志。
     */
    public function createTenant(OperateLogRequest $op, TenantSaveReqVO $req): int
    {
        $operator = $op->operator();
        [$tenantId, $records] = Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $req): array {
            $this->validTenantNameDuplicate($conn, $req->name, null);
            $this->validTenantWebsiteDuplicate($conn, $req->websites, null);
            $package = $this->validTenantPackage($conn, $req->packageId);
            // 请求带 id 时照写（BeanUtils 拷贝），之后的角色、账号、联系人都用实际写入的编号
            $tenantId = $this->tenants->insert($conn, [
                'id' => $req->id,
                'name' => $req->name,
                'contact_name' => $req->contactName,
                'contact_mobile' => $req->contactMobile,
                'status' => $req->status,
                'websites' => TenantDO::joinWebsites($req->websites),
                'package_id' => $req->packageId,
                'expire_time' => $this->formatExpireTime($req->expireTime),
                'account_count' => $req->accountCount,
            ], $operator);
            $scope = TenantScope::of($tenantId);
            $records = [];
            // TenantServiceImpl#createRole：系统内置的租户管理员角色，授予套餐菜单
            [$roleId, $roleRecord] = $this->roles->createRole(
                $conn,
                $scope,
                $operator,
                RoleSaveReqVO::of(self::ROLE_NAME_TENANT_ADMIN, RoleCode::TENANT_ADMIN, 0, '系统自动生成'),
                RoleType::SYSTEM,
            );
            $records[] = $roleRecord;
            $this->permissions->assignRoleMenu($conn, $scope, $operator, $roleId, self::roleMenuIds($package->menuIds ?? []));
            // TenantServiceImpl#createUser（TenantConvert#convert02）
            [$userId, $userRecord] = $this->users->createUserInTransaction(
                $conn,
                $scope,
                DataPermissionScope::ignore(self::CREATE_IGNORE),
                $operator,
                new UserSaveReqVO(null, $req->username, $req->contactName, null, null, null, null, $req->contactMobile, null, null, $req->password),
            );
            if ($userRecord !== null) {
                $records[] = $userRecord;
            }
            $this->permissions->assignUserRole($conn, $scope, $operator, $userId, [$roleId]);
            $this->tenants->update($conn, $tenantId, ['contact_user_id' => $userId], $operator);

            return [$tenantId, $records];
        });
        OperateLogs::dispatch($this->logs, $this->logger, $tenantId, $op, ...$records);

        return $tenantId;
    }

    /**
     * TenantServiceImpl#updateTenant：只写非 null 的字段；套餐变化时同一事务里按新套餐调整该租户各角色的菜单。
     */
    public function updateTenant(?int $operator, TenantSaveReqVO $req): void
    {
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $req): void {
            $old = $this->validateUpdateTenant($conn, $req->id, true);
            $this->validTenantNameDuplicate($conn, $req->name, $old->id);
            $this->validTenantWebsiteDuplicate($conn, $req->websites, $old->id);
            $package = $this->lockPackagesForUpdate($conn, $old->packageId, $req->packageId);
            $values = [
                'name' => $req->name,
                'contact_name' => $req->contactName,
                'status' => $req->status,
                'package_id' => $req->packageId,
                'expire_time' => $this->formatExpireTime($req->expireTime),
                'account_count' => $req->accountCount,
            ];
            if ($req->contactMobile !== null) {
                $values['contact_mobile'] = $req->contactMobile;
            }
            if ($req->websites !== null) {
                $values['websites'] = TenantDO::joinWebsites($req->websites);
            }
            $this->tenants->update($conn, $old->id, $values, $operator);
            if ($old->packageId !== $req->packageId) {
                $this->updateTenantRoleMenu($conn, $operator, $old->id, $package->menuIds ?? []);
            }
        }, Transactions::READ_COMMITTED);
    }

    /**
     * TenantServiceImpl#deleteTenant。
     */
    public function deleteTenant(?int $operator, int $id): void
    {
        $this->validateUpdateTenant($this->conn, $id, false);
        $this->tenants->deleteByIds($this->conn, [$id], $operator);
    }

    /**
     * TenantServiceImpl#deleteTenantList：按顺序校验，null 成员报「租户不存在」（selectById(null) 为 null）；空集合直接成功。
     */
    public function deleteTenantList(?int $operator, LongList $ids): void
    {
        foreach ($ids->beforeNull() as $id) {
            $this->validateUpdateTenant($this->conn, $id, false);
        }
        if ($ids->hasNull()) {
            throw ServiceException::of(ErrorCode::tenantNotExists());
        }
        $this->tenants->deleteByIds($this->conn, $ids->values, $operator);
    }

    public function getTenant(int $id): ?TenantDO
    {
        return $this->tenants->selectById($this->conn, $id);
    }

    /**
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<TenantDO>}
     */
    public function getTenantPage(PageParam $page, ?string $name, ?string $contactName, ?string $contactMobile, ?int $status, array $createTime): array
    {
        return $this->tenants->selectPage($this->conn, $page, $name, $contactName, $contactMobile, $status, $createTime);
    }

    /**
     * TenantPackageServiceImpl#createTenantPackage。请求带 id 时照写。menuIds 含 null 成员时同 Java 把 null 存进 JSON 列
     * （`[null]`，共用 E2E test_package_null_menu），写租户角色菜单时才失败（roleMenuIds）。
     */
    public function createTenantPackage(?int $operator, TenantPackageSaveReqVO $req): int
    {
        $this->validatePackageNameUnique($this->conn, null, $req->name);
        $menuIds = self::packageMenuIds($req->menuIds);

        return $this->packages->insert($this->conn, [
            'id' => $req->id,
            'name' => $req->name,
            'status' => $req->status,
            'remark' => $req->remark,
            'menu_ids' => JsonLongSet::encode($menuIds),
        ], $operator);
    }

    /**
     * TenantPackageServiceImpl#updateTenantPackage：菜单（按 HashSet 遍历顺序逐个比较，CollUtil.isEqualList）变化时，同一
     * 事务里调整使用该套餐的每个租户的角色菜单。
     */
    public function updateTenantPackage(?int $operator, TenantPackageSaveReqVO $req): void
    {
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $req): void {
            if ($req->id === null) {
                throw ServiceException::of(ErrorCode::tenantPackageNotExists());
            }
            $old = $this->packages->selectById($conn, $req->id, true)
                ?? throw ServiceException::of(ErrorCode::tenantPackageNotExists());
            $this->validatePackageNameUnique($conn, $old->id, $req->name);
            $menuIds = self::packageMenuIds($req->menuIds);
            $values = ['name' => $req->name, 'status' => $req->status, 'menu_ids' => JsonLongSet::encode($menuIds)];
            if ($req->remark !== null) {
                $values['remark'] = $req->remark;
            }
            $this->packages->update($conn, $old->id, $values, $operator);
            // 按 HashSet 遍历顺序逐个比较（含 null 成员）
            if ($old->menuIds === $menuIds) {
                return;
            }
            foreach ($this->tenants->selectListByPackageId($conn, $old->id) as $tenant) {
                $this->updateTenantRoleMenu($conn, $operator, $tenant->id, $menuIds);
            }
        }, Transactions::READ_COMMITTED);
    }

    /**
     * TenantPackageServiceImpl#deleteTenantPackage。
     */
    public function deleteTenantPackage(?int $operator, int $id): void
    {
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $id): void {
            if ($this->packages->selectById($conn, $id, true) === null) {
                throw ServiceException::of(ErrorCode::tenantPackageNotExists());
            }
            $this->validateTenantPackageUnused($conn, $id);
            $this->packages->deleteByIds($conn, [$id], $operator);
        }, Transactions::READ_COMMITTED);
    }

    /**
     * TenantPackageServiceImpl#deleteTenantPackageList：不校验是否存在；null 成员计数为 0、删除时匹配不到行。
     */
    public function deleteTenantPackageList(?int $operator, LongList $ids): void
    {
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $ids): void {
            $this->packages->lockByIds($conn, $ids->values);
            foreach ($ids->values as $id) {
                $this->validateTenantPackageUnused($conn, $id);
            }
            $this->packages->deleteByIds($conn, $ids->values, $operator);
        }, Transactions::READ_COMMITTED);
    }

    public function getTenantPackage(int $id): ?TenantPackageDO
    {
        return $this->packages->selectById($this->conn, $id);
    }

    /**
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<TenantPackageDO>}
     */
    public function getTenantPackagePage(PageParam $page, ?string $name, ?int $status, ?string $remark, array $createTime): array
    {
        return $this->packages->selectPage($this->conn, $page, $name, $status, $remark, $createTime);
    }

    /**
     * @return list<TenantPackageDO>
     */
    public function getTenantPackageListByStatus(int $status): array
    {
        return $this->packages->selectListByStatus($this->conn, $status);
    }

    /**
     * TenantServiceImpl#updateTenantRoleMenu：租户管理员角色的菜单改为套餐菜单，其它角色取与套餐菜单的交集。其它角色的
     * 现有菜单按 PermissionServiceImpl#getRoleMenuListByRoleId 取：超级管理员角色（不看状态）为全部菜单。套餐菜单含 null
     * 成员（历史数据）时，租户管理员角色写关联表失败（roleMenuIds），其它角色取交集不含 null。
     *
     * @param list<int|null> $menuIds
     */
    private function updateTenantRoleMenu(ConnectionInterface $conn, ?int $operator, int $tenantId, array $menuIds): void
    {
        $scope = TenantScope::of($tenantId);
        foreach ($this->permissionRepository->selectRoleList($conn, $scope) as $role) {
            if ($role->code === RoleCode::TENANT_ADMIN) {
                $this->permissions->assignRoleMenu($conn, $scope, $operator, $role->id, self::roleMenuIds($menuIds));
                $this->logger->info('租户管理员的菜单改为套餐菜单', ['roleId' => $role->id, 'tenantId' => $tenantId]);

                continue;
            }
            $current = $role->code === RoleCode::SUPER_ADMIN
                ? $this->permissionRepository->selectAllMenuIds($conn)
                : $this->permissionRepository->selectMenuIdsByRoleIds($conn, $scope, [$role->id]);
            $kept = array_values(array_filter($current, static fn(int $id): bool => in_array($id, $menuIds, true)));
            $this->permissions->assignRoleMenu($conn, $scope, $operator, $role->id, $kept);
            $this->logger->info('角色的菜单与套餐取交集', ['roleId' => $role->id, 'tenantId' => $tenantId]);
        }
    }

    /**
     * TenantServiceImpl#validateUpdateTenant：存在且不是系统租户；lock 时对租户行加排他锁（事务里调用）。
     */
    private function validateUpdateTenant(ConnectionInterface $conn, ?int $id, bool $lock): TenantDO
    {
        if ($id === null) {
            throw ServiceException::of(ErrorCode::tenantNotExists());
        }
        $tenant = $lock ? $this->tenants->lockById($conn, $id) : $this->tenants->selectById($conn, $id);
        if ($tenant === null) {
            throw ServiceException::of(ErrorCode::tenantNotExists());
        }
        if ($tenant->packageId === PermissionService::PACKAGE_ID_SYSTEM) {
            throw ServiceException::of(ErrorCode::tenantCanNotUpdateSystem());
        }

        return $tenant;
    }

    /**
     * TenantServiceImpl#validTenantNameDuplicate：TenantMapper#selectByName 是 selectOne，库里已有多个同名未删除租户
     * （历史数据）时 MyBatis-Plus 抛 TooManyResultsException，按系统异常返回。
     */
    private function validTenantNameDuplicate(ConnectionInterface $conn, string $name, ?int $id): void
    {
        $found = self::selectOne($this->tenants->selectByName($conn, $name), 'system_tenant.name');
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::tenantNameDuplicate(), $name);
        }
    }

    /**
     * TenantServiceImpl#validTenantWebsiteDuplicate：每个域名按 FIND_IN_SET 查，排除自身后仍有即重复。null 成员在 Java 里
     * 是 `FIND_IN_SET(NULL, websites) > 0`，结果为 NULL、查不到行，这里直接跳过；空串成员照常查询。
     *
     * @param list<string|null>|null $websites
     */
    private function validTenantWebsiteDuplicate(ConnectionInterface $conn, ?array $websites, ?int $excludeId): void
    {
        foreach ($websites ?? [] as $website) {
            if ($website === null) {
                continue;
            }
            $rows = array_filter(
                $this->tenants->selectListByWebsite($conn, $website),
                static fn(TenantDO $tenant): bool => $excludeId === null || $tenant->id !== $excludeId,
            );
            if ($rows !== []) {
                throw ServiceException::of(ErrorCode::tenantWebsiteDuplicate(), $website);
            }
        }
    }

    /**
     * TenantPackageServiceImpl#validTenantPackage：存在且开启。在调用方事务里对套餐行加共享锁，与套餐改菜单
     * 串行。
     */
    private function validTenantPackage(ConnectionInterface $conn, int $id): TenantPackageDO
    {
        $package = $this->packages->selectById($conn, $id, Db::sharedLock($conn))
            ?? throw ServiceException::of(ErrorCode::tenantPackageNotExists());
        if ($package->status === CommonStatus::DISABLE) {
            throw ServiceException::of(ErrorCode::tenantPackageDisable(), $package->name);
        }

        return $package;
    }

    /**
     * 修改租户时的套餐锁：校验并共享锁新套餐；套餐变化时原套餐也加共享锁（只用于互斥，不校验状态，允许从禁用的套餐
     * 迁出），两行按编号升序加锁。
     */
    private function lockPackagesForUpdate(ConnectionInterface $conn, int $oldId, int $newId): TenantPackageDO
    {
        if ($oldId < $newId) {
            $this->packages->selectById($conn, $oldId, Db::sharedLock($conn));
        }
        $package = $this->validTenantPackage($conn, $newId);
        if ($oldId > $newId) {
            $this->packages->selectById($conn, $oldId, Db::sharedLock($conn));
        }

        return $package;
    }

    /**
     * TenantPackageServiceImpl#validateTenantPackageNameUnique：名字为空白（StrUtil.isBlank）时不校验；selectByName 是
     * selectOne，已有多个同名套餐（历史数据）时按系统异常返回。
     */
    private function validatePackageNameUnique(ConnectionInterface $conn, ?int $id, string $name): void
    {
        if (AdminUserManageService::isBlank($name)) {
            return;
        }
        $found = self::selectOne($this->packages->selectByName($conn, $name), 'system_tenant_package.name');
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::tenantPackageNameDuplicate());
        }
    }

    private function validateTenantPackageUnused(ConnectionInterface $conn, int $id): void
    {
        if ($this->tenants->countByPackageId($conn, $id) > 0) {
            throw ServiceException::of(ErrorCode::tenantPackageUsed());
        }
    }

    /**
     * 套餐菜单按 Java HashSet 去重与遍历顺序保存，null 成员照留。
     *
     * @return list<int|null>
     */
    private static function packageMenuIds(LongList $menuIds): array
    {
        return JsonLongSet::hashSetOrder($menuIds->withNull());
    }

    /**
     * 套餐菜单写入租户管理员角色（PermissionServiceImpl#assignRoleMenu 逐个插 system_role_menu）：库里的套餐菜单含 null
     * 成员时，Java 插入 menu_id 为 NULL 的行违反 NOT NULL，写库失败、整个事务回滚，这里在同一位置按系统异常抛出。
     *
     * @param list<int|null> $menuIds
     * @return list<int>
     */
    private static function roleMenuIds(array $menuIds): array
    {
        $ids = array_values(array_filter($menuIds, static fn(?int $id): bool => $id !== null));
        if (count($ids) !== count($menuIds)) {
            throw new \RuntimeException("Column 'menu_id' cannot be null（套餐菜单含 null 成员，写 system_role_menu 失败）");
        }

        return $ids;
    }

    /**
     * MyBatis-Plus selectOne：多于一行时抛 TooManyResultsException（系统异常）。rows 由 Repository 最多取两行。
     *
     * @template T
     * @param list<T> $rows
     * @return T|null
     */
    private static function selectOne(array $rows, string $column): mixed
    {
        if (count($rows) > 1) {
            throw new \RuntimeException('One record is expected, but the query result is multiple records（' . $column . '）');
        }

        return $rows[0] ?? null;
    }

    /**
     * LocalDateTime 写入 datetime 列：带小数秒传给 MySQL，按 JDBC 的写法由 MySQL 舍入到秒。
     */
    private function formatExpireTime(\DateTimeImmutable $time): string
    {
        return $time->setTimezone($this->config->zone())->format('Y-m-d H:i:s.u');
    }
}
