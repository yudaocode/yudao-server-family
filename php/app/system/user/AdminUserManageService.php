<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ErrorCode as Code;
use app\framework\common\exception\ServiceException;
use app\framework\datapermission\DataPermissionScope;
use app\framework\db\JsonLongSet;
use app\framework\db\Transactions;
use app\framework\operatelog\LogDiff;
use app\framework\operatelog\OperateLogRecord;
use app\framework\operatelog\OperateLogRequest;
use app\framework\operatelog\OperateLogs;
use app\framework\operatelog\OperateLogWriter;
use app\framework\tenant\TenantScope;
use app\framework\web\binding\LongList;
use app\framework\web\PageParam;
use app\framework\web\Validation;
use app\infra\api\ConfigApi;
use app\system\dept\DeptDO;
use app\system\dept\DeptService;
use app\system\dict\DictDataService;
use app\system\enums\ErrorCode;
use app\system\enums\RoleCode;
use app\system\oauth2\OAuth2TokenService;
use app\system\permission\grant\PermissionRepository;
use app\system\permission\grant\PermissionService;
use app\system\permission\role\RoleDO;
use app\system\post\PostDO;
use app\system\post\PostRepository;
use app\system\post\PostService;
use app\system\tenant\TenantRepository;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

/**
 * 用户管理与个人中心（Java AdminUserServiceImpl 中登录以外的部分）。与 AdminUserService 分开，避免
 * PermissionService、OAuth2TokenService → AdminUserService 的构造循环。
 *
 * 用户查询、计数、更新、删除都受部门数据权限约束（DataPermissionScope）；validateUserForCreateOrUpdate 忽略数据权限
 * （DataPermissionUtils.executeIgnore）。创建、修改、删除、重置密码带 `@LogRecord`：事务提交成功后写操作日志。
 *
 * 与 Java 的差异：停用、删除用户在同一 READ COMMITTED 事务里先锁用户行再吊销令牌，令牌缓存在提交后清理（同 Go）；
 * 修改用户的昵称、头像变化时 Java 发 AdminUserProfileUpdateMessage 给下游（如 IM），这里没有下游，不发送。
 */
final class AdminUserManageService
{
    public const string LOG_TYPE = 'SYSTEM 用户';
    /** AdminUserServiceImpl.USER_REGISTER_ENABLED_KEY。 */
    public const string USER_REGISTER_ENABLED_KEY = 'system.user.register-enabled';
    private const string DICT_TYPE_USER_SEX = 'system_user_sex';

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly AdminUserRepository $repository,
        private readonly AdminUserService $users,
        private readonly PermissionRepository $permissionRepository,
        private readonly PermissionService $permissions,
        private readonly DeptService $depts,
        private readonly PostService $posts,
        private readonly PostRepository $postRepository,
        private readonly DictDataService $dicts,
        private readonly TenantRepository $tenants,
        private readonly OAuth2TokenService $tokens,
        private readonly OperateLogWriter $logs,
        private readonly LoggerInterface $logger,
        private readonly ConfigApi $configs,
    ) {}

    private static function validateIgnore(): DataPermissionScope
    {
        return DataPermissionScope::ignore('AdminUserServiceImpl#validateUserForCreateOrUpdate DataPermissionUtils.executeIgnore');
    }

    /**
     * AdminUserServiceImpl#createUser（@Transactional）：校验租户账号额度（计数受数据权限约束）与唯一性，插入用户和用户岗位，
     * 提交后写「创建用户」日志。
     */
    public function createUser(OperateLogRequest $op, TenantScope $scope, DataPermissionScope $data, UserSaveReqVO $req): int
    {
        [$id, $record] = Transactions::run(
            $this->conn,
            fn(ConnectionInterface $conn): array => $this->createUserInTransaction($conn, $scope, $data, $op->operator(), $req),
        );
        $this->dispatch($scope, $op, $record);

        return $id;
    }

    /**
     * AdminUserServiceImpl#createUser 的事务内部分（创建租户时也在租户事务里调用）：返回编号与「创建用户」日志（昵称为空时
     * mzt 不记录，为 null）。
     *
     * @return array{0: int, 1: ?OperateLogRecord}
     */
    public function createUserInTransaction(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data, ?int $operator, UserSaveReqVO $req): array
    {
        $this->validateAccountCount($conn, $scope, $data);
        $this->validateUserForCreateOrUpdate($conn, $scope, null, $req);
        if ($req->password === null) {
            // 带 id 创建时跳过了密码校验，Java BCrypt 编码 null 抛异常
            throw new \RuntimeException('密码为 null');
        }
        if ($req->nickname === null) {
            // system_users.nickname 为 NOT NULL，Java 插入 null 时写库失败
            throw new \RuntimeException('system_users.nickname 不能为 null');
        }
        $postIds = $req->postIds === null ? null : JsonLongSet::hashSetOrder($req->postIds->values);
        $id = $this->repository->insert($conn, $scope, [
            'id' => $req->id,
            'username' => $req->username,
            'password' => AdminUserService::encodePassword($req->password),
            'nickname' => $req->nickname,
            'remark' => $req->remark,
            'dept_id' => $req->deptId,
            'post_ids' => JsonLongSet::encode($postIds),
            'email' => $req->email,
            'mobile' => $req->mobile,
            'sex' => $req->sex,
            'avatar' => $req->avatar,
            'status' => CommonStatus::ENABLE,
        ], $operator);
        if ($postIds !== null && $postIds !== []) {
            $this->postRepository->insertUserPosts($conn, $scope, $id, $postIds, $operator);
        }

        return [$id, self::record('创建用户', $id, $req->nickname, '创建了用户【' . $req->nickname . '】')];
    }

    /**
     * AdminUserServiceImpl#registerUser（不在事务里，每条语句各自提交）：注册开关的值不是 "true" 时拒绝 → 租户账号额度
     * （计数受数据权限约束：匿名注册没有登录用户，不限范围）→ 账号唯一（validateUserForCreateOrUpdate 只带账号）→ 插入
     * 开启状态的用户。operator 为请求携带的有效令牌对应的用户（审计字段），匿名为 null。
     */
    public function registerUser(TenantScope $scope, DataPermissionScope $data, ?int $operator, string $username, string $nickname, string $password): AdminUserDO
    {
        if ($this->configs->getConfigValueByKey(self::USER_REGISTER_ENABLED_KEY) !== 'true') {
            throw ServiceException::of(ErrorCode::userRegisterDisabled());
        }
        $this->validateAccountCount($this->conn, $scope, $data);
        $this->validateUnique($this->conn, $scope, self::validateIgnore(), null, 'username', $username, ErrorCode::userUsernameExists());
        $id = $this->repository->insert($this->conn, $scope, [
            'username' => $username,
            'password' => AdminUserService::encodePassword($password),
            'nickname' => $nickname,
            'status' => CommonStatus::ENABLE,
        ], $operator);

        return $this->repository->selectById($this->conn, $scope, $id) ?? throw new \RuntimeException('注册的用户 ' . $id . ' 读不到');
    }

    /**
     * AdminUserServiceImpl#updateUser（@Transactional）：不改密码；只写非 null 的字段（更新受数据权限约束，范围外的用户
     * 不更新但照常成功）；用户岗位按请求重建（postIds 为 null 时清空关联表，但不改 post_ids 列）；提交后写带字段差异的日志。
     */
    public function updateUser(OperateLogRequest $op, TenantScope $scope, DataPermissionScope $data, UserSaveReqVO $req): void
    {
        $record = Transactions::run($this->conn, function (ConnectionInterface $conn) use ($op, $scope, $data, $req): ?OperateLogRecord {
            $old = $this->validateUserForCreateOrUpdate($conn, $scope, $req->id, $req);
            if ($old === null || $req->id === null) {
                // updateById 的 id 为 null 时不更新；岗位按 null 查不到已有的，每次都全部插入，为 null 的 user_id 不写，取列
                // 默认值 0；昵称、头像不为 null 时要与旧用户比较，旧用户为 null，按系统异常，岗位一起回滚
                $this->postRepository->insertUserPosts($conn, $scope, 0, JsonLongSet::hashSetOrder($req->postIdValues()), $op->operator());
                if ($req->nickname !== null || $req->avatar !== null) {
                    throw new \RuntimeException('修改用户没有编号');
                }

                return null;
            }
            $values = array_filter([
                'username' => $req->username,
                'nickname' => $req->nickname,
                'remark' => $req->remark,
                'dept_id' => $req->deptId,
                'post_ids' => $req->postIds === null ? null : JsonLongSet::encode($req->postIds->values),
                'email' => $req->email,
                'mobile' => $req->mobile,
                'sex' => $req->sex,
                'avatar' => $req->avatar,
            ], static fn(mixed $value): bool => $value !== null);
            $this->repository->updateScoped($conn, $scope, $data, $req->id, $values, $op->operator());
            $this->updateUserPost($conn, $scope, $op->operator(), $req->id, $req->postIdValues());
            $diff = (string) $this->userDiff($conn, $scope, $data, $old, $req);

            return self::record('更新用户', $req->id, $old->nickname, '更新了用户【' . $old->nickname . '】: ' . $diff, $diff);
        });
        $this->dispatch($scope, $op, $record);
    }

    /**
     * AdminUserServiceImpl#updateUserPassword(id, password)：提交后写「重置用户密码」日志。
     */
    public function updateUserPassword(OperateLogRequest $op, TenantScope $scope, DataPermissionScope $data, int $id, string $password): void
    {
        $record = $this->updateUserPasswordIn($this->conn, $op->operator(), $scope, $data, $id, $password);
        $this->dispatch($scope, $op, $record);
    }

    /**
     * AdminUserServiceImpl#updateUserPassword(id, password) 在调用方的连接（事务）上执行（找回密码），返回提交后要写的
     * 「重置用户密码」日志，由调用方在提交后交给 dispatchLog。
     */
    public function updateUserPasswordIn(ConnectionInterface $conn, ?int $operator, TenantScope $scope, DataPermissionScope $data, int $id, string $password): ?OperateLogRecord
    {
        $user = $this->validateUserExists($conn, $scope, $data, $id);
        $this->repository->updateScoped($conn, $scope, $data, $id, ['password' => AdminUserService::encodePassword($password)], $operator);

        return self::record('重置用户密码', $id, $user->nickname, '重置了用户【' . $user->nickname . '】的密码');
    }

    /**
     * 事务提交后写操作日志（匿名请求不写，见 OperateLogs::dispatch）。
     */
    public function dispatchLog(TenantScope $scope, OperateLogRequest $op, ?OperateLogRecord $record): void
    {
        $this->dispatch($scope, $op, $record);
    }

    /**
     * AdminUserServiceImpl#updateUserStatus（READ_COMMITTED）：禁用时校验不是管理员；用户行匹配且为禁用时在同一事务里
     * 吊销该用户的令牌（状态本来就是禁用的幂等请求也吊销，Java updateById 按匹配行数判断），提交后清缓存。
     */
    public function updateUserStatus(?int $operator, TenantScope $scope, DataPermissionScope $data, int $id, int $status): void
    {
        $tokens = Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $scope, $data, $id, $status): array {
            $this->validateUserExists($conn, $scope, $data, $id);
            $disable = $status === CommonStatus::DISABLE;
            if ($disable) {
                $this->validateUserNotAdmin($conn, $scope, $id, ErrorCode::userAdminNotAllowDisable());
            }
            $matched = $this->repository->lockScoped($conn, $scope, $data, $id);
            $this->repository->updateScoped($conn, $scope, $data, $id, ['status' => $status], $operator);

            return $matched && $disable ? $this->tokens->removeAdminUserTokens($conn, $scope, [$id], $operator) : [];
        }, Transactions::READ_COMMITTED);
        $this->tokens->uncacheAfterCommit($tokens);
    }

    /**
     * AdminUserServiceImpl#deleteUser（READ_COMMITTED）：删除成功时同一事务里吊销令牌；删除用户角色与用户岗位；提交后清
     * 缓存并写「删除用户」日志。
     */
    public function deleteUser(OperateLogRequest $op, TenantScope $scope, DataPermissionScope $data, int $id): void
    {
        [$tokens, $record] = Transactions::run($this->conn, function (ConnectionInterface $conn) use ($op, $scope, $data, $id): array {
            $user = $this->validateUserExists($conn, $scope, $data, $id);
            $this->validateUserNotAdmin($conn, $scope, $id, ErrorCode::userAdminNotAllowDelete());
            $tokens = [];
            if ($this->repository->deleteScoped($conn, $scope, $data, $id, $op->operator()) > 0) {
                $tokens = $this->tokens->removeAdminUserTokens($conn, $scope, [$id], $op->operator());
            }
            $this->permissions->processUserDeleted($conn, $scope, $id);
            $this->postRepository->deleteUserPosts($conn, $scope, $id, null);

            return [$tokens, self::record('删除用户', $id, $user->nickname, '删除了用户【' . $user->nickname . '】')];
        }, Transactions::READ_COMMITTED);
        $this->tokens->uncacheAfterCommit($tokens);
        $this->dispatch($scope, $op, $record);
    }

    /**
     * AdminUserServiceImpl#deleteUserList（READ_COMMITTED）：先逐个校验不是管理员；按编号升序去重删除；只吊销实际删除的
     * 用户的令牌；没有操作日志。
     *
     * ids 含 null 成员时，Java 校验（null 没有角色，通过）、删除之后，在 processUserDeleted(null) 的
     * `@CacheEvict(key = "#userId")` 上因缓存键为 null 抛 IllegalArgumentException，整体回滚、按系统异常返回。
     */
    public function deleteUserList(?int $operator, TenantScope $scope, DataPermissionScope $data, LongList $ids): void
    {
        $tokens = Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $scope, $data, $ids): array {
            foreach ($ids->values as $id) {
                $this->validateUserNotAdmin($conn, $scope, $id, ErrorCode::userAdminNotAllowDelete());
            }
            if ($ids->hasNull()) {
                throw new \RuntimeException('批量删除用户的编号含 null（缓存键为 null）');
            }
            $sorted = array_values(array_unique($ids->values));
            sort($sorted);
            $deleted = [];
            foreach ($sorted as $id) {
                if ($this->repository->deleteScoped($conn, $scope, $data, $id, $operator) > 0) {
                    $deleted[] = $id;
                }
            }
            $tokens = $this->tokens->removeAdminUserTokens($conn, $scope, $deleted, $operator);
            foreach ($ids->values as $id) {
                $this->permissions->processUserDeleted($conn, $scope, $id);
                $this->postRepository->deleteUserPosts($conn, $scope, $id, null);
            }

            return $tokens;
        }, Transactions::READ_COMMITTED);
        $this->tokens->uncacheAfterCommit($tokens);
    }

    /**
     * AdminUserServiceImpl#getUserPage：按角色筛选时先取角色的用户（没有时直接返回空页）；按部门筛选时包含子部门
     * （子部门查询受数据权限约束）。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<AdminUserDO>}
     */
    public function getUserPage(
        TenantScope $scope,
        DataPermissionScope $data,
        PageParam $page,
        ?string $username,
        ?string $mobile,
        ?int $status,
        array $createTime,
        ?int $deptId,
        ?int $roleId,
    ): array {
        $userIds = null;
        if ($roleId !== null) {
            $userIds = array_values(array_unique($this->permissionRepository->selectUserIdsByRoleId($this->conn, $scope, $roleId)));
            if ($userIds === []) {
                return [0, []];
            }
        }
        $deptIds = null;
        if ($deptId !== null) {
            $deptIds = array_map(static fn(DeptDO $dept): int => $dept->id, $this->depts->getChildDeptList($scope, $data, [$deptId]));
            $deptIds[] = $deptId;
        }

        return $this->repository->selectPage($this->conn, $scope, $data, $page, $username, $mobile, $status, $createTime, $deptIds, $userIds);
    }

    /**
     * AdminUserServiceImpl#getUserList(ids)。
     *
     * @param list<int> $ids
     * @return list<AdminUserDO>
     */
    public function getUserList(TenantScope $scope, DataPermissionScope $data, array $ids): array
    {
        return $this->repository->selectScopedByIds($this->conn, $scope, $data, $ids);
    }

    /**
     * @return list<AdminUserDO>
     */
    public function getUserListByStatus(TenantScope $scope, DataPermissionScope $data, int $status, ?int $deptId): array
    {
        return $this->repository->selectScopedListByStatus($this->conn, $scope, $data, $status, $deptId);
    }

    /**
     * @return list<AdminUserDO>
     */
    public function getUserListByNickname(TenantScope $scope, DataPermissionScope $data, string $nickname): array
    {
        return $this->repository->selectScopedListByNickname($this->conn, $scope, $data, $nickname);
    }

    /**
     * AdminUserServiceImpl#getUser（受数据权限约束）。
     */
    public function getUser(TenantScope $scope, DataPermissionScope $data, int $id): ?AdminUserDO
    {
        return $this->repository->selectScopedById($this->conn, $scope, $data, $id);
    }

    /**
     * 用户所在部门的名称（DeptService#getDeptMap，受数据权限约束）。
     *
     * @param list<AdminUserDO> $users
     * @return array<int, string>
     */
    public function getDeptNames(TenantScope $scope, DataPermissionScope $data, array $users): array
    {
        $ids = [];
        foreach ($users as $user) {
            if ($user->deptId !== null) {
                $ids[] = $user->deptId;
            }
        }
        if ($ids === []) {
            return [];
        }

        return array_map(static fn(DeptDO $dept): string => $dept->name, $this->depts->getDeptMap($this->conn, $scope, $data, $ids));
    }

    // ---------- 个人中心 ----------

    /**
     * UserProfileController#getUserProfile（@DataPermission(enable = false)）：取不到登录用户时 Java NPE，按系统异常返回。
     *
     * @return array{
     *     id: int, username: string, nickname: string, email: ?string, mobile: ?string, sex: ?int, avatar: ?string,
     *     loginIp: ?string, loginDate: ?\DateTimeImmutable, createTime: ?\DateTimeImmutable,
     *     roles: list<array{id: int, name: string}>, dept: array{id: int, name: string, parentId: int}|null,
     *     posts: list<array{id: int, name: string}>|null,
     * }
     */
    public function getUserProfile(TenantScope $scope, int $userId): array
    {
        $ignore = DataPermissionScope::ignore('UserProfileController#getUserProfile @DataPermission(enable = false)');
        $user = $this->repository->selectScopedById($this->conn, $scope, $ignore, $userId)
            ?? throw new \RuntimeException('登录用户不存在');
        $roleIds = $this->permissions->getUserRoleIdListByUserId($scope, $userId);
        $roles = $this->permissionRepository->selectRolesByIds($this->conn, $scope, $roleIds);
        $dept = null;
        if ($user->deptId !== null) {
            $found = $this->depts->getDeptMap($this->conn, $scope, $ignore, [$user->deptId])[$user->deptId] ?? null;
            $dept = $found?->toSimpleRespVO();
        }
        $posts = null;
        if ($user->postIds !== null && $user->postIds !== []) {
            $posts = array_map(static fn(PostDO $post): array => $post->toSimpleRespVO(), $this->posts->getPostList($this->conn, $scope, $user->postIds));
        }

        return [
            'id' => $user->id,
            'username' => $user->username,
            'nickname' => $user->nickname,
            'email' => $user->email,
            'mobile' => $user->mobile,
            'sex' => $user->sex,
            'avatar' => $user->avatar,
            'loginIp' => $user->loginIp,
            'loginDate' => $user->loginDate,
            'createTime' => $user->createTime,
            'roles' => array_map(static fn(RoleDO $role): array => ['id' => $role->id, 'name' => $role->name], $roles),
            'dept' => $dept,
            'posts' => $posts,
        ];
    }

    /**
     * AdminUserServiceImpl#updateUserProfile（受数据权限约束）：校验存在、邮箱与手机唯一后只写非 null 的字段。
     */
    public function updateUserProfile(TenantScope $scope, DataPermissionScope $data, int $userId, UserProfileUpdateReqVO $req): void
    {
        $this->validateUserExists($this->conn, $scope, $data, $userId);
        $this->validateUnique($this->conn, $scope, $data, $userId, 'email', $req->email, ErrorCode::userEmailExists());
        $this->validateUnique($this->conn, $scope, $data, $userId, 'mobile', $req->mobile, ErrorCode::userMobileExists());
        $values = array_filter([
            'nickname' => $req->nickname,
            'email' => $req->email,
            'mobile' => $req->mobile,
            'sex' => $req->sex,
            'avatar' => $req->avatar,
        ], static fn(mixed $value): bool => $value !== null);
        $this->repository->updateScoped($this->conn, $scope, $data, $userId, $values, $userId);
    }

    /**
     * AdminUserServiceImpl#updateUserPassword(id, reqVO)：校验旧密码后更新（受数据权限约束）。
     */
    public function updateUserProfilePassword(TenantScope $scope, DataPermissionScope $data, int $userId, UserProfileUpdatePasswordReqVO $req): void
    {
        $user = $this->validateUserExists($this->conn, $scope, $data, $userId);
        if (!$this->users->isPasswordMatch($req->oldPassword, $user->password)) {
            throw ServiceException::of(ErrorCode::userPasswordFailed());
        }
        $this->repository->updateScoped($this->conn, $scope, $data, $userId, ['password' => AdminUserService::encodePassword($req->newPassword)], $userId);
    }

    // ---------- 校验 ----------

    /**
     * TenantServiceImpl#handleTenantInfo + userMapper.selectCount()：租户内（受数据权限约束的）用户数达到账号额度时拒绝。
     */
    private function validateAccountCount(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data): void
    {
        $tenantId = $scope->id() ?? throw new \RuntimeException('创建用户需要租户上下文');
        // getTenant 取不到时 Java NPE
        $accountCount = $this->tenants->selectAccountCount($conn, $tenantId) ?? throw new \RuntimeException('当前租户不存在');
        if ($this->repository->countScoped($conn, $scope, $data) >= $accountCount) {
            throw ServiceException::of(ErrorCode::userCountMax(), $accountCount);
        }
    }

    /**
     * AdminUserServiceImpl#validateUserForCreateOrUpdate（忽略数据权限）：用户存在、账号、手机、邮箱唯一、部门存在且开启、
     * 岗位存在且开启。postIds 含 null 成员时 Java validatePostList 先遍历到 null（HashSet 里排在桶 0），报岗位不存在。
     */
    private function validateUserForCreateOrUpdate(ConnectionInterface $conn, TenantScope $scope, ?int $id, UserSaveReqVO $req): ?AdminUserDO
    {
        $ignore = self::validateIgnore();
        $old = null;
        if ($id !== null) {
            $old = $this->repository->selectScopedById($conn, $scope, $ignore, $id) ?? throw ServiceException::of(ErrorCode::userNotExists());
        }
        $this->validateUnique($conn, $scope, $ignore, $id, 'username', $req->username, ErrorCode::userUsernameExists());
        $this->validateUnique($conn, $scope, $ignore, $id, 'mobile', $req->mobile, ErrorCode::userMobileExists());
        $this->validateUnique($conn, $scope, $ignore, $id, 'email', $req->email, ErrorCode::userEmailExists());
        if ($req->deptId !== null) {
            $this->depts->validateDeptList($conn, $scope, $ignore, [$req->deptId]);
        }
        if ($req->postIds !== null && $req->postIds->hasNull()) {
            throw ServiceException::of(ErrorCode::postNotFound());
        }
        $this->posts->validatePostList($conn, $scope, JsonLongSet::hashSetOrder($req->postIdValues()));

        return $old;
    }

    /**
     * validateUsernameUnique、validateMobileUnique、validateEmailUnique：空白值跳过（StrUtil.isBlank）。
     */
    private function validateUnique(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data, ?int $id, string $column, ?string $value, Code $code): void
    {
        if ($value === null || self::isBlank($value)) {
            return;
        }
        $found = $this->repository->selectScopedByColumn($conn, $scope, $data, $column, $value);
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of($code);
        }
    }

    /**
     * Hutool StrUtil.isBlank（Validation::isHutoolBlank）。
     */
    public static function isBlank(string $value): bool
    {
        return Validation::isHutoolBlank($value);
    }

    private function validateUserExists(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data, int $id): AdminUserDO
    {
        return $this->repository->selectScopedById($conn, $scope, $data, $id) ?? throw ServiceException::of(ErrorCode::userNotExists());
    }

    /**
     * AdminUserServiceImpl#validateUserNotAdmin：用户有超级管理员或租户管理员角色（不看角色状态）时拒绝。
     */
    private function validateUserNotAdmin(ConnectionInterface $conn, TenantScope $scope, int $id, Code $code): void
    {
        $roleIds = array_values(array_unique($this->permissionRepository->selectUserRoleIds($conn, $scope, $id)));
        foreach ($this->permissionRepository->selectRolesByIds($conn, $scope, $roleIds) as $role) {
            if ($role->code === RoleCode::SUPER_ADMIN || $role->code === RoleCode::TENANT_ADMIN) {
                throw ServiceException::of($code);
            }
        }
    }

    /**
     * AdminUserServiceImpl#updateUserPost：按 Java HashSet 的顺序新增缺少的、删除多余的。
     *
     * @param list<int> $postIds
     */
    private function updateUserPost(ConnectionInterface $conn, TenantScope $scope, ?int $operator, int $userId, array $postIds): void
    {
        $current = JsonLongSet::hashSetOrder($this->postRepository->selectUserPostIds($conn, $scope, $userId));
        $wanted = JsonLongSet::hashSetOrder($postIds);
        $this->postRepository->insertUserPosts($conn, $scope, $userId, array_values(array_diff($wanted, $current)), $operator);
        $this->postRepository->deleteUserPosts($conn, $scope, $userId, array_values(array_diff($current, $wanted)));
    }

    /**
     * UserSaveReqVO 上 @DiffLogField 字段的差异：部门显示部门名（DeptParseFunction，受数据权限约束，查不到为空串），岗位
     * 显示岗位名（PostParseFunction），性别显示字典标签（SexParseFunction）。
     */
    private function userDiff(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data, AdminUserDO $old, UserSaveReqVO $req): LogDiff
    {
        $deptName = function (?int $id) use ($conn, $scope, $data): string {
            if ($id === null) {
                return '';
            }

            return $this->depts->getDeptMap($conn, $scope, $data, [$id])[$id]->name ?? '';
        };
        $postName = fn(int $id): string => $this->posts->getPostList($conn, $scope, [$id])[0]->name ?? '';
        $sexLabel = fn(?string $value): string => $value === null || $value === ''
            ? '' : ($this->dicts->parseDictDataLabel($conn, self::DICT_TYPE_USER_SEX, $value) ?? '');
        $oldSex = $old->sex === null ? null : (string) $old->sex;
        $newSex = $req->sex === null ? null : (string) $req->sex;
        $oldPosts = JsonLongSet::hashSetOrder($old->postIds ?? []);
        $newPosts = JsonLongSet::hashSetOrder($req->postIdValues());

        return (new LogDiff())
            ->scalar('username', '用户账号', $old->username, $req->username)
            ->scalar('nickname', '用户昵称', $old->nickname, $req->nickname)
            ->scalar('remark', '备注', $old->remark, $req->remark)
            ->scalarShown(
                'deptId',
                '部门',
                $old->deptId === null ? null : (string) $old->deptId,
                $req->deptId === null ? null : (string) $req->deptId,
                $deptName($old->deptId),
                $deptName($req->deptId),
            )
            ->set(
                'postIds',
                '岗位',
                array_map($postName, array_values(array_diff($newPosts, $oldPosts))),
                array_map($postName, array_values(array_diff($oldPosts, $newPosts))),
            )
            ->scalar('email', '用户邮箱', $old->email, $req->email)
            ->scalar('mobile', '手机号码', $old->mobile, $req->mobile)
            ->scalarShown('sex', '用户性别', $oldSex, $newSex, $sexLabel($oldSex), $sexLabel($newSex))
            ->scalar('avatar', '用户头像', $old->avatar, $req->avatar);
    }

    /**
     * 用户操作日志；模板里的变量全部为空串时 mzt 不记录（LogRecordInterceptor#saveLog）。
     */
    private static function record(string $subType, int $bizId, ?string $nickname, string $action, string $extra = ''): ?OperateLogRecord
    {
        if (($nickname ?? '') === '' && $extra === '') {
            return null;
        }

        return new OperateLogRecord(self::LOG_TYPE, $subType, $bizId, $action);
    }

    private function dispatch(TenantScope $scope, OperateLogRequest $op, ?OperateLogRecord $record): void
    {
        if ($record !== null) {
            OperateLogs::dispatch($this->logs, $this->logger, $scope->id(), $op, $record);
        }
    }
}
