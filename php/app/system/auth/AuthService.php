<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\captcha\CaptchaEngine;
use app\framework\config\YudaoConfig;
use app\framework\exception\GlobalErrorCode;
use app\framework\exception\ServiceException;
use app\framework\security\LoginUser;
use app\framework\tenant\TenantScope;
use app\system\Enums;
use app\system\ErrorCode;
use app\system\logger\LoginLogService;
use app\system\oauth2\OAuth2AccessTokenDO;
use app\system\oauth2\OAuth2TokenService;
use app\system\permission\MenuDO;
use app\system\permission\PermissionService;
use app\system\permission\RoleDO;
use app\system\user\AdminUserDO;
use app\system\user\AdminUserService;
use Psr\Log\LoggerInterface;

/**
 * 管理端认证（Java AdminAuthServiceImpl、AuthController#getPermissionInfo）。
 *
 * 登录流程不在事务里：每一步的登录日志立即落库，后续失败也保留（与 Java 一致）。
 */
final class AuthService
{
    public function __construct(
        private readonly AdminUserService $users,
        private readonly OAuth2TokenService $tokens,
        private readonly LoginLogService $loginLogs,
        private readonly PermissionService $permissions,
        private readonly CaptchaEngine $captcha,
        private readonly YudaoConfig $config,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * AdminAuthServiceImpl#login：验证码 → 账号密码 → 状态 → 记录日志并创建令牌。
     *
     * @return array<string, mixed>
     */
    public function login(TenantScope $scope, LoginClient $client, AuthLoginReqVO $req): array
    {
        $this->validateCaptcha($scope, $client, $req);
        $user = $this->authenticate($scope, $client, $req->username, $req->password);
        if ($req->socialType !== null) {
            // 登录时绑定社交用户：社交登录不在本阶段范围（php/AGENTS.md「与 Java 的差异」）
            throw ServiceException::of(GlobalErrorCode::notImplemented());
        }

        return $this->createTokenAfterLoginSuccess($scope, $client, $user, $req->username, Enums::LOGIN_LOG_TYPE_USERNAME);
    }

    /**
     * AdminAuthServiceImpl#refreshToken；请求带有效访问令牌时，新令牌的审计字段记该用户。
     *
     * @return array<string, mixed>
     */
    public function refreshToken(TenantScope $scope, LoginClient $client, string $refreshToken): array
    {
        return self::loginResp($this->tokens->refreshAccessToken($scope, $refreshToken, Enums::OAUTH2_CLIENT_ID_DEFAULT, $client->operator));
    }

    /**
     * AdminAuthServiceImpl#logout(token, logType)：令牌不存在时什么都不做；删除成功后记录登出日志。主动登出为
     * LOGOUT_SELF（200），管理端删除令牌为 LOGOUT_DELETE（202）。
     */
    public function logout(TenantScope $scope, LoginClient $client, string $accessToken, int $logType = Enums::LOGIN_LOG_TYPE_LOGOUT): void
    {
        $removed = $this->tokens->removeAccessToken($scope, $accessToken);
        if ($removed === null) {
            return;
        }
        $username = '';
        if ($removed->userType === LoginUser::USER_TYPE_ADMIN) {
            $username = $this->users->getUser($scope, $removed->userId)->username ?? '';
        }
        $this->createLoginLog($scope, $client, $removed->userId, $removed->userType, $username, $logType, Enums::LOGIN_RESULT_SUCCESS);
    }

    /**
     * AuthController#getPermissionInfo（@DataPermission(enable = false)）。用户不存在时返回 null。
     *
     * @return array<string, mixed>|null
     */
    public function getPermissionInfo(TenantScope $scope, int $userId): ?array
    {
        $user = $this->users->getUser($scope, $userId);
        if ($user === null) {
            return null;
        }
        $result = ['user' => self::userVO($user), 'roles' => [], 'permissions' => [], 'menus' => []];
        $roleIds = $this->permissions->getUserRoleIdListByUserId($scope, $userId);
        if ($roleIds === []) {
            return $result;
        }
        $roles = PermissionService::enableRoles($this->permissions->getRoleList($scope, $roleIds));
        $menus = PermissionService::filterDisableMenus(
            $this->permissions->getMenuList($this->permissions->getRoleMenuListByRoleId($scope, $roles)),
        );
        $result['roles'] = array_values(array_unique(array_map(static fn(RoleDO $role): string => $role->code, $roles)));
        $result['permissions'] = array_values(array_unique(array_map(static fn(MenuDO $menu): string => $menu->permission, $menus)));
        $result['menus'] = $this->buildMenuTree($menus);

        return $result;
    }

    /**
     * 开启验证码时先按 CodeEnableGroup 校验非空，再做二次校验；不通过时记 CAPTCHA_CODE_ERROR 日志。
     */
    private function validateCaptcha(TenantScope $scope, LoginClient $client, AuthLoginReqVO $req): void
    {
        if (!$this->config->captchaEnable) {
            return;
        }
        if ($req->captchaVerification === null || $req->captchaVerification === '') {
            throw ServiceException::invalidParam('验证码不能为空');
        }
        $message = $this->captcha->verification($req->captchaVerification);
        if ($message === null) {
            return;
        }
        $this->createLoginLog($scope, $client, null, LoginUser::USER_TYPE_ADMIN, $req->username, Enums::LOGIN_LOG_TYPE_USERNAME, Enums::LOGIN_RESULT_CAPTCHA_CODE_ERROR);

        throw ServiceException::of(ErrorCode::authLoginCaptchaCodeError(), $message);
    }

    /**
     * AdminAuthServiceImpl#authenticate。
     */
    private function authenticate(TenantScope $scope, LoginClient $client, string $username, string $password): AdminUserDO
    {
        $user = $this->users->getUserByUsername($scope, $username);
        if ($user === null) {
            $this->createLoginLog($scope, $client, null, LoginUser::USER_TYPE_ADMIN, $username, Enums::LOGIN_LOG_TYPE_USERNAME, Enums::LOGIN_RESULT_BAD_CREDENTIALS);

            throw ServiceException::of(ErrorCode::authLoginBadCredentials());
        }
        if (!$this->users->isPasswordMatch($password, $user->password)) {
            $this->createLoginLog($scope, $client, $user->id, LoginUser::USER_TYPE_ADMIN, $username, Enums::LOGIN_LOG_TYPE_USERNAME, Enums::LOGIN_RESULT_BAD_CREDENTIALS);

            throw ServiceException::of(ErrorCode::authLoginBadCredentials());
        }
        $this->validateUserStatus($scope, $client, $user, $username, Enums::LOGIN_LOG_TYPE_USERNAME);

        return $user;
    }

    private function validateUserStatus(TenantScope $scope, LoginClient $client, AdminUserDO $user, string $username, int $logType): void
    {
        if ($user->status !== Enums::STATUS_DISABLE) {
            return;
        }
        $this->createLoginLog($scope, $client, $user->id, LoginUser::USER_TYPE_ADMIN, $username, $logType, Enums::LOGIN_RESULT_USER_DISABLED);

        throw ServiceException::of(ErrorCode::authLoginUserDisabled());
    }

    /**
     * @return array<string, mixed>
     */
    private function createTokenAfterLoginSuccess(TenantScope $scope, LoginClient $client, AdminUserDO $user, string $username, int $logType): array
    {
        $this->validateUserStatus($scope, $client, $user, $username, $logType);
        $this->createLoginLog($scope, $client, $user->id, LoginUser::USER_TYPE_ADMIN, $username, $logType, Enums::LOGIN_RESULT_SUCCESS);
        $created = $this->tokens->createAccessToken($scope, $user->id, LoginUser::USER_TYPE_ADMIN, Enums::OAUTH2_CLIENT_ID_DEFAULT, $client->operator);

        return self::loginResp($created);
    }

    private function createLoginLog(TenantScope $scope, LoginClient $client, ?int $userId, int $userType, string $username, int $logType, int $result): void
    {
        $this->loginLogs->createLoginLog($scope, $logType, $userId, $userType, $username, $result, $client->ip, $client->userAgent, $client->operator);
        // Java 登出日志走 createLogoutLog，不更新最后登录信息
        if ($userId !== null && $result === Enums::LOGIN_RESULT_SUCCESS
            && $logType !== Enums::LOGIN_LOG_TYPE_LOGOUT && $logType !== Enums::LOGIN_LOG_TYPE_LOGOUT_DELETE) {
            $this->users->updateUserLogin($scope, $userId, $client->ip, $client->operator);
        }
    }

    /**
     * AuthLoginRespVO。
     *
     * @return array<string, mixed>
     */
    private static function loginResp(OAuth2AccessTokenDO $token): array
    {
        return [
            'userId' => $token->userId,
            'accessToken' => $token->accessToken,
            'refreshToken' => $token->refreshToken,
            'expiresTime' => $token->expiresTime,
        ];
    }

    /**
     * @return array<string, mixed>
     */
    private static function userVO(AdminUserDO $user): array
    {
        return [
            'id' => $user->id,
            'nickname' => $user->nickname,
            'avatar' => $user->avatar,
            'deptId' => $user->deptId,
            'username' => $user->username,
            'email' => $user->email,
        ];
    }

    /**
     * AuthConvert#buildMenuTree：去掉按钮，按 sort 稳定排序，挂到父节点下；找不到父节点的丢弃；没有子菜单时 children 为 null。
     *
     * @param list<MenuDO> $menus
     * @return list<array<string, mixed>>
     */
    private function buildMenuTree(array $menus): array
    {
        $menus = array_values(array_filter($menus, static fn(MenuDO $menu): bool => $menu->type !== Enums::MENU_TYPE_BUTTON));
        $indexed = [];
        foreach ($menus as $index => $menu) {
            $indexed[] = [$index, $menu];
        }
        usort($indexed, static fn(array $a, array $b): int => [$a[1]->sort, $a[0]] <=> [$b[1]->sort, $b[0]]);
        $menus = array_map(static fn(array $item): MenuDO => $item[1], $indexed);
        $ids = [];
        foreach ($menus as $menu) {
            $ids[$menu->id] = true;
        }
        foreach ($menus as $menu) {
            if ($menu->parentId !== Enums::MENU_ID_ROOT && !isset($ids[$menu->parentId])) {
                $this->logger->info('[buildRouterTree] 找不到父资源', ['id' => $menu->id, 'parentId' => $menu->parentId]);
            }
        }
        $count = count($menus);
        $childrenOf = static function (int $parent, int $depth) use (&$childrenOf, $menus, $count): ?array {
            $result = null;
            foreach ($menus as $menu) {
                if ($menu->parentId !== $parent || $menu->id === $parent) {
                    continue;
                }
                $result[] = [
                    'id' => $menu->id,
                    'parentId' => $menu->parentId,
                    'name' => $menu->name,
                    'path' => $menu->path,
                    'component' => $menu->component,
                    'componentName' => $menu->componentName,
                    'icon' => $menu->icon,
                    'visible' => $menu->visible,
                    'keepAlive' => $menu->keepAlive,
                    'alwaysShow' => $menu->alwaysShow,
                    'children' => $depth < $count ? $childrenOf($menu->id, $depth + 1) : null,
                ];
            }

            return $result;
        };

        return $childrenOf(Enums::MENU_ID_ROOT, 0) ?? [];
    }
}
