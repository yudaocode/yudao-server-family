<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ServiceException;
use app\framework\datapermission\DataPermissionScope;
use app\framework\db\JsonLongSet;
use app\framework\db\Transactions;
use app\framework\tenant\TenantScope;
use app\framework\web\Validation;
use app\infra\api\ConfigApi;
use app\system\dept\DeptService;
use app\system\enums\ErrorCode;
use app\system\enums\RoleCode;
use app\system\oauth2\OAuth2TokenService;
use app\system\permission\grant\PermissionRepository;
use think\db\ConnectionInterface;

/**
 * AdminUserServiceImpl#importUserList（@Transactional(rollbackFor = Exception.class, isolation = READ_COMMITTED)）。
 *
 * 与 Java 的差异：同名用户在数据权限范围之外时，Java 的 selectByUsername 受数据权限约束查不到，插入撞唯一索引按系统异常
 * 返回；这里改为按「用户账号已经存在」记入失败（同 Go）。禁用的令牌在同一事务里吊销，提交后清缓存。
 */
final class UserImportService
{
    /** AdminUserServiceImpl.USER_INIT_PASSWORD_KEY。 */
    public const string USER_INIT_PASSWORD_KEY = 'system.user.init-password';

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly AdminUserRepository $repository,
        private readonly DeptService $depts,
        private readonly PermissionRepository $permissionRepository,
        private readonly OAuth2TokenService $tokens,
        private readonly ConfigApi $configs,
    ) {}

    /**
     * @param list<UserImportExcelVO> $importUsers
     */
    public function importUserList(?int $operator, TenantScope $scope, DataPermissionScope $data, array $importUsers, bool $updateSupport): UserImportRespVO
    {
        if ($importUsers === []) {
            throw ServiceException::of(ErrorCode::userImportListIsEmpty());
        }
        $initPassword = $this->configs->getConfigValueByKey(self::USER_INIT_PASSWORD_KEY);
        if ($initPassword === null || $initPassword === '') {
            throw ServiceException::of(ErrorCode::userImportInitPassword());
        }
        $resp = new UserImportRespVO();
        $tokens = Transactions::run(
            $this->conn,
            fn(ConnectionInterface $conn): array => $this->importInTransaction($conn, $operator, $scope, $data, $importUsers, $updateSupport, $initPassword, $resp),
            Transactions::READ_COMMITTED,
        );
        $this->tokens->uncacheAfterCommit($tokens);

        return $resp;
    }

    /**
     * UserSaveReqVO（带初始密码）上的约束违规，按字段声明顺序，格式同 ConstraintViolationException#getMessage：
     * 「字段: 信息」以「, 」连接；没有违规返回空串。
     */
    public static function violations(UserImportExcelVO $row, string $password): string
    {
        $data = [
            'username' => $row->username,
            'nickname' => $row->nickname,
            'email' => $row->email,
            'mobile' => $row->mobile,
            'password' => $password,
        ];
        $rules = [
            'username' => [
                Validation::notBlank('用户账号不能为空'),
                Validation::pattern('/^[a-zA-Z0-9]{4,30}\z/', '用户账号由 数字、字母 组成'),
                Validation::length(4, 30, '用户账号长度为 4-30 个字符'),
            ],
            'nickname' => [Validation::length(0, 30, '用户昵称长度不能超过30个字符')],
            'email' => [
                Validation::email('邮箱格式不正确'),
                Validation::length(0, 50, '邮箱长度不能超过 50 个字符'),
            ],
            'mobile' => [Validation::mobile('手机号格式不正确')],
            'password' => [Validation::length(4, 16, '密码长度为 4-16 位')],
        ];
        $messages = [];
        foreach ($rules as $field => $closures) {
            foreach ($closures as $rule) {
                $result = $rule($data[$field], $data);
                if ($result !== true) {
                    $messages[] = $field . ': ' . $result;
                }
            }
        }

        return implode(', ', $messages);
    }

    /**
     * @param list<UserImportExcelVO> $importUsers
     * @return list<string> 要清理缓存的令牌
     */
    private function importInTransaction(
        ConnectionInterface $conn,
        ?int $operator,
        TenantScope $scope,
        DataPermissionScope $data,
        array $importUsers,
        bool $updateSupport,
        string $initPassword,
        UserImportRespVO $resp,
    ): array {
        $ignore = DataPermissionScope::ignore('AdminUserServiceImpl#validateUserForCreateOrUpdate DataPermissionUtils.executeIgnore');
        $disabledIds = [];
        $index = 0;
        foreach ($importUsers as $importUser) {
            ++$index;
            $violations = self::violations($importUser, $initPassword);
            if ($violations !== '') {
                $username = $importUser->username;
                $resp->putFailure($username === null || Validation::isHutoolBlank($username) ? '第 ' . $index . ' 行' : $username, $violations);

                continue;
            }
            $username = (string) $importUser->username;
            try {
                $this->validateForImport($conn, $scope, $ignore, $importUser);
            } catch (ServiceException $e) {
                $resp->putFailure($username, $e->errorMsg);

                continue;
            }
            $exist = $this->repository->selectScopedByColumn($conn, $scope, $data, 'username', $username);
            if ($exist === null) {
                if ($this->repository->selectScopedByColumn($conn, $scope, $ignore, 'username', $username) !== null) {
                    $resp->putFailure($username, ErrorCode::userUsernameExists()->msg);

                    continue;
                }
                if ($importUser->nickname === null) {
                    // system_users.nickname 为 NOT NULL，Java 插入 null 时写库失败，整体回滚
                    throw new \RuntimeException('system_users.nickname 不能为 null');
                }
                $this->repository->insert($conn, $scope, [
                    'username' => $username,
                    'password' => AdminUserService::encodePassword($initPassword),
                    'nickname' => $importUser->nickname,
                    'dept_id' => $importUser->deptId,
                    'post_ids' => JsonLongSet::encode([]),
                    'email' => $importUser->email,
                    'mobile' => $importUser->mobile,
                    'sex' => $importUser->sex,
                    'status' => $importUser->status,
                ], $operator);
                $resp->createUsernames[] = $username;

                continue;
            }
            if (!$updateSupport) {
                $resp->putFailure($username, ErrorCode::userUsernameExists()->msg);

                continue;
            }
            $disable = $importUser->status === CommonStatus::DISABLE;
            if ($disable) {
                try {
                    $this->validateUserNotAdmin($conn, $scope, $exist->id);
                } catch (ServiceException $e) {
                    $resp->putFailure($username, $e->errorMsg);

                    continue;
                }
            }
            $matched = $this->repository->lockScoped($conn, $scope, $data, $exist->id);
            $values = array_filter([
                'username' => $username,
                'nickname' => $importUser->nickname,
                'dept_id' => $importUser->deptId,
                'email' => $importUser->email,
                'mobile' => $importUser->mobile,
                'sex' => $importUser->sex,
                'status' => $importUser->status,
            ], static fn(mixed $value): bool => $value !== null);
            $this->repository->updateScoped($conn, $scope, $data, $exist->id, $values, $operator);
            if ($matched && $disable) {
                $disabledIds[$exist->id] = $exist->id;
            }
            $resp->updateUsernames[] = $username;
        }

        return $this->tokens->removeAdminUserTokens($conn, $scope, array_values($disabledIds), $operator);
    }

    /**
     * validateUserForCreateOrUpdate(null, null, mobile, email, deptId, null)：手机、邮箱唯一、部门存在且开启（忽略数据权限）。
     */
    private function validateForImport(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $ignore, UserImportExcelVO $row): void
    {
        if ($row->mobile !== null && !Validation::isHutoolBlank($row->mobile)
            && $this->repository->selectScopedByColumn($conn, $scope, $ignore, 'mobile', $row->mobile) !== null) {
            throw ServiceException::of(ErrorCode::userMobileExists());
        }
        if ($row->email !== null && !Validation::isHutoolBlank($row->email)
            && $this->repository->selectScopedByColumn($conn, $scope, $ignore, 'email', $row->email) !== null) {
            throw ServiceException::of(ErrorCode::userEmailExists());
        }
        if ($row->deptId !== null) {
            $this->depts->validateDeptList($conn, $scope, $ignore, [$row->deptId]);
        }
    }

    /**
     * AdminUserServiceImpl#validateUserNotAdmin（禁用）：用户有超级管理员或租户管理员角色时拒绝。
     */
    private function validateUserNotAdmin(ConnectionInterface $conn, TenantScope $scope, int $id): void
    {
        $roleIds = array_values(array_unique($this->permissionRepository->selectUserRoleIds($conn, $scope, $id)));
        foreach ($this->permissionRepository->selectRolesByIds($conn, $scope, $roleIds) as $role) {
            if ($role->code === RoleCode::SUPER_ADMIN || $role->code === RoleCode::TENANT_ADMIN) {
                throw ServiceException::of(ErrorCode::userAdminNotAllowDisable());
            }
        }
    }
}
