<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\captcha\CaptchaEngine;
use app\framework\common\enums\CommonStatus;
use app\framework\common\enums\UserType;
use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\datapermission\DataPermissionScope;
use app\framework\db\Transactions;
use app\framework\operatelog\OperateLogRecord;
use app\framework\operatelog\OperateLogRequest;
use app\framework\tenant\TenantScope;
use app\system\enums\ErrorCode;
use app\system\enums\LoginLogType;
use app\system\enums\LoginResult;
use app\system\enums\MenuType;
use app\system\enums\OAuth2ClientConstants;
use app\system\enums\SmsScene;
use app\system\logger\LoginLogService;
use app\system\oauth2\OAuth2AccessTokenDO;
use app\system\oauth2\OAuth2TokenService;
use app\system\permission\grant\PermissionService;
use app\system\permission\menu\MenuDO;
use app\system\permission\role\RoleDO;
use app\system\sms\SmsCodeService;
use app\system\social\SocialClientService;
use app\system\social\SocialUserBindReqVO;
use app\system\social\SocialUserService;
use app\system\user\AdminUserDO;
use app\system\user\AdminUserManageService;
use app\system\user\AdminUserService;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

/**
 * 管理端认证（Java AdminAuthServiceImpl、AuthController#getPermissionInfo）。
 *
 * 登录流程不在事务里：每一步的登录日志立即落库，后续失败也保留（与 Java 一致）。
 */
final class AuthService
{
    /** AdminAuthQrcodeServiceImpl.QRCODE_PREFIX：手机端识别登录二维码的前缀，不含领取凭证。 */
    private const string QRCODE_PREFIX = 'YuDaoLogin:';

    public function __construct(
        private readonly AdminUserService $users,
        private readonly OAuth2TokenService $tokens,
        private readonly LoginLogService $loginLogs,
        private readonly PermissionService $permissions,
        private readonly CaptchaEngine $captcha,
        private readonly YudaoConfig $config,
        private readonly LoggerInterface $logger,
        private readonly SmsCodeService $smsCodes,
        private readonly AdminUserManageService $userManage,
        private readonly ConnectionInterface $conn,
        private readonly AuthQrcodeStore $qrcodes,
        private readonly SocialClientService $socialClients,
        private readonly SocialUserService $socialUsers,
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
            // 密码通过后绑定社交用户；可取用同一 code、state 的社交登录留下的接续记录（php/AGENTS.md 第 13 节「社交登录」）
            $code = (string) $req->socialCode;
            $state = (string) $req->socialState;
            $this->socialUsers->bindSocialUser($scope, $user->id, UserType::ADMIN, $req->socialType, $code, $state, $client->operator, true);
        }

        return $this->createTokenAfterLoginSuccess($scope, $client, $user, $req->username, LoginLogType::LOGIN_USERNAME);
    }

    /**
     * AdminAuthServiceImpl 经 SocialClientService#getAuthorizeUrl：管理员类型的社交客户端。
     */
    public function socialAuthRedirect(TenantScope $scope, int $socialType, string $redirectUri): string
    {
        return $this->socialClients->getAuthorizeUrl($scope, $socialType, UserType::ADMIN, $redirectUri);
    }

    /**
     * AdminAuthServiceImpl#socialLogin：授权码换取社交用户 → 绑定的管理员（没有绑定报 1_002_000_005）→ 用户存在 → 状态 →
     * 记录登录日志（101，账号为用户名）并创建令牌。
     *
     * @return array<string, mixed>
     */
    public function socialLogin(TenantScope $scope, LoginClient $client, SocialUserBindReqVO $req): array
    {
        $userId = $this->socialUsers->getSocialUserByCode($scope, UserType::ADMIN, $req->type, $req->code, $req->state);
        if ($userId === null) {
            throw ServiceException::of(ErrorCode::authThirdLoginNotBind());
        }
        $user = $this->users->getUser($scope, $userId) ?? throw ServiceException::of(ErrorCode::userNotExists());

        return $this->createTokenAfterLoginSuccess($scope, $client, $user, $user->username, LoginLogType::LOGIN_SOCIAL);
    }

    /**
     * AdminAuthServiceImpl#register：图形验证码（不通过报 1_002_000_008，不写登录日志）→ 注册用户 → 记录登录日志（类型
     * 100，账号为请求的账号）并创建令牌。
     *
     * @return array<string, mixed>
     */
    public function register(TenantScope $scope, DataPermissionScope $data, LoginClient $client, AuthRegisterReqVO $req): array
    {
        if ($this->config->captchaEnable) {
            if ($req->captchaVerification === null || $req->captchaVerification === '') {
                throw ServiceException::invalidParam('验证码不能为空');
            }
            $message = $this->captcha->verification($req->captchaVerification);
            if ($message !== null) {
                throw ServiceException::of(ErrorCode::authRegisterCaptchaCodeError(), $message);
            }
        }
        $user = $this->userManage->registerUser($scope, $data, $client->operator, $req->username, $req->nickname, $req->password);

        return $this->createTokenAfterLoginSuccess($scope, $client, $user, $req->username, LoginLogType::LOGIN_USERNAME);
    }

    /**
     * AdminAuthQrcodeServiceImpl#createAuthQrcode：编号与领取凭证各是一个 simpleUUID，Redis 只存凭证的 SHA-256 摘要；
     * 二维码内容不含凭证。
     *
     * @return array{qrcodeId: string, secret: string, qrContent: string, expiresIn: int}
     */
    public function createAuthQrcode(TenantScope $scope): array
    {
        $qrcodeId = OAuth2TokenService::generateToken();
        $secret = OAuth2TokenService::generateToken();
        $this->qrcodes->create($scope, $qrcodeId, hash('sha256', $secret));

        return [
            'qrcodeId' => $qrcodeId,
            'secret' => $secret,
            'qrContent' => self::QRCODE_PREFIX . $qrcodeId,
            'expiresIn' => AuthQrcodeStore::EXPIRE_SECONDS,
        ];
    }

    /**
     * AdminAuthQrcodeServiceImpl#confirmAuthQrcode：登录用户确认；过期或已领取报 1_002_000_009，已被别的用户确认报
     * 1_002_000_010，同一用户重复确认照常成功。
     */
    public function confirmAuthQrcode(TenantScope $scope, string $qrcodeId, int $userId): void
    {
        $this->qrcodes->confirm($scope, $qrcodeId, $userId);
    }

    /**
     * AdminAuthServiceImpl#qrcodeLogin（@DataPermission(enable = false)）：等待确认时只返回状态；已确认时二维码随领取删除，
     * 用户不存在报 1_002_003_003，否则记录登录日志（类型 105，账号为用户的账号）并创建令牌。
     *
     * @return array{status: int, login: array<string, mixed>|null}
     */
    public function qrcodeLogin(TenantScope $scope, LoginClient $client, AuthQrcodePollReqVO $req): array
    {
        [$status, $userId] = $this->qrcodes->poll($scope, $req->qrcodeId, hash('sha256', $req->secret));
        if ($userId === null) {
            return ['status' => $status, 'login' => null];
        }
        $user = $this->users->getUser($scope, $userId) ?? throw ServiceException::of(ErrorCode::userNotExists());

        return ['status' => $status, 'login' => $this->createTokenAfterLoginSuccess($scope, $client, $user, $user->username, LoginLogType::LOGIN_QRCODE)];
    }

    /**
     * AdminAuthServiceImpl#sendSmsCode：找回密码场景先做图形验证码校验（关闭验证码时跳过），再校验手机号对应的用户存在，
     * 然后发送验证码。
     */
    public function sendSmsCode(TenantScope $scope, LoginClient $client, AuthSmsSendReqVO $req): void
    {
        if ($req->scene === SmsScene::ADMIN_MEMBER_RESET_PASSWORD && $this->config->captchaEnable) {
            if ($req->captchaVerification === null || $req->captchaVerification === '') {
                throw ServiceException::invalidParam('验证码不能为空');
            }
            $message = $this->captcha->verification($req->captchaVerification);
            if ($message !== null) {
                throw ServiceException::of(ErrorCode::authRegisterCaptchaCodeError(), $message);
            }
        }
        if ($this->users->getUserByMobile($scope, $req->mobile) === null) {
            throw ServiceException::of(ErrorCode::authMobileNotExists());
        }
        $this->smsCodes->sendSmsCode($scope, $client->operator, $req->mobile, $req->scene, $client->ip);
    }

    /**
     * AdminAuthServiceImpl#smsLogin：使用验证码（不在事务里）→ 按手机号取用户（不存在报 1_002_003_003）→ 记录登录日志
     * （类型 103，账号为手机号）并创建令牌。
     *
     * @return array<string, mixed>
     */
    public function smsLogin(TenantScope $scope, LoginClient $client, AuthSmsLoginReqVO $req): array
    {
        $this->smsCodes->useSmsCode(null, $scope, $client->operator, $req->mobile, $req->code, SmsScene::ADMIN_MEMBER_LOGIN, $client->ip);
        $user = $this->users->getUserByMobile($scope, $req->mobile);
        if ($user === null) {
            throw ServiceException::of(ErrorCode::userNotExists());
        }

        return $this->createTokenAfterLoginSuccess($scope, $client, $user, $req->mobile, LoginLogType::LOGIN_MOBILE);
    }

    /**
     * AdminAuthServiceImpl#resetPassword（@Transactional）：按手机号取用户（不存在报 1_002_003_010）→ 使用验证码 → 更新
     * 密码，三步在同一事务、同一连接上；改密码失败时验证码不被消费。已有的令牌不吊销（同 Java）。请求带有效令牌时提交后写
     * 「重置用户密码」操作日志，匿名时不写。
     */
    public function resetPassword(TenantScope $scope, LoginClient $client, OperateLogRequest $op, AuthResetPasswordReqVO $req): void
    {
        /** @var ?OperateLogRecord $record */
        $record = Transactions::run($this->conn, function (ConnectionInterface $conn) use ($scope, $client, $op, $req): ?OperateLogRecord {
            $user = $this->users->getUserByMobile($scope, $req->mobile, $conn);
            if ($user === null) {
                throw ServiceException::of(ErrorCode::userMobileNotExists());
            }
            $this->smsCodes->useSmsCode($conn, $scope, $client->operator, $req->mobile, $req->code, SmsScene::ADMIN_MEMBER_RESET_PASSWORD, $client->ip);

            // 免登录接口没有登录用户，数据权限规则不生效
            return $this->userManage->updateUserPasswordIn($conn, $op->operator(), $scope, DataPermissionScope::ignore('找回密码'), $user->id, $req->password);
        });
        $this->userManage->dispatchLog($scope, $op, $record);
    }

    /**
     * AdminAuthServiceImpl#refreshToken；请求带有效访问令牌时，新令牌的审计字段记该用户。
     *
     * @return array<string, mixed>
     */
    public function refreshToken(TenantScope $scope, LoginClient $client, string $refreshToken): array
    {
        return self::loginResp($this->tokens->refreshAccessToken($scope, $refreshToken, OAuth2ClientConstants::CLIENT_ID_DEFAULT, $client->operator));
    }

    /**
     * AdminAuthServiceImpl#logout(token, logType)：令牌不存在时什么都不做；删除成功后记录登出日志。主动登出为
     * LOGOUT_SELF（200），管理端删除令牌为 LOGOUT_DELETE（202）。
     */
    public function logout(TenantScope $scope, LoginClient $client, string $accessToken, int $logType = LoginLogType::LOGOUT_SELF): void
    {
        $removed = $this->tokens->removeAccessToken($scope, $accessToken, $client->operator);
        if ($removed === null) {
            return;
        }
        $username = '';
        if ($removed->userType === UserType::ADMIN) {
            $username = $this->users->getUser($scope, $removed->userId)->username ?? '';
        }
        $this->createLoginLog($scope, $client, $removed->userId, $removed->userType, $username, $logType, LoginResult::SUCCESS);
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
        $this->createLoginLog($scope, $client, null, UserType::ADMIN, $req->username, LoginLogType::LOGIN_USERNAME, LoginResult::CAPTCHA_CODE_ERROR);

        throw ServiceException::of(ErrorCode::authLoginCaptchaCodeError(), $message);
    }

    /**
     * AdminAuthServiceImpl#authenticate。
     */
    private function authenticate(TenantScope $scope, LoginClient $client, string $username, string $password): AdminUserDO
    {
        $user = $this->users->getUserByUsername($scope, $username);
        if ($user === null) {
            $this->createLoginLog($scope, $client, null, UserType::ADMIN, $username, LoginLogType::LOGIN_USERNAME, LoginResult::BAD_CREDENTIALS);

            throw ServiceException::of(ErrorCode::authLoginBadCredentials());
        }
        if (!$this->users->isPasswordMatch($password, $user->password)) {
            $this->createLoginLog($scope, $client, $user->id, UserType::ADMIN, $username, LoginLogType::LOGIN_USERNAME, LoginResult::BAD_CREDENTIALS);

            throw ServiceException::of(ErrorCode::authLoginBadCredentials());
        }
        $this->validateUserStatus($scope, $client, $user, $username, LoginLogType::LOGIN_USERNAME);

        return $user;
    }

    private function validateUserStatus(TenantScope $scope, LoginClient $client, AdminUserDO $user, string $username, int $logType): void
    {
        if ($user->status !== CommonStatus::DISABLE) {
            return;
        }
        $this->createLoginLog($scope, $client, $user->id, UserType::ADMIN, $username, $logType, LoginResult::USER_DISABLED);

        throw ServiceException::of(ErrorCode::authLoginUserDisabled());
    }

    /**
     * @return array<string, mixed>
     */
    private function createTokenAfterLoginSuccess(TenantScope $scope, LoginClient $client, AdminUserDO $user, string $username, int $logType): array
    {
        $this->validateUserStatus($scope, $client, $user, $username, $logType);
        $this->createLoginLog($scope, $client, $user->id, UserType::ADMIN, $username, $logType, LoginResult::SUCCESS);
        $created = $this->tokens->createAccessToken($scope, $user->id, UserType::ADMIN, OAuth2ClientConstants::CLIENT_ID_DEFAULT, $client->operator);

        return self::loginResp($created);
    }

    private function createLoginLog(TenantScope $scope, LoginClient $client, ?int $userId, int $userType, string $username, int $logType, int $result): void
    {
        $this->loginLogs->createLoginLog($scope, $logType, $userId, $userType, $username, $result, $client->ip, $client->userAgent, $client->operator);
        // Java 登出日志走 createLogoutLog，不更新最后登录信息
        if ($userId !== null && $result === LoginResult::SUCCESS
            && $logType !== LoginLogType::LOGOUT_SELF && $logType !== LoginLogType::LOGOUT_DELETE) {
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
        $menus = array_values(array_filter($menus, static fn(MenuDO $menu): bool => $menu->type !== MenuType::BUTTON));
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
            if ($menu->parentId !== MenuDO::ID_ROOT && !isset($ids[$menu->parentId])) {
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

        return $childrenOf(MenuDO::ID_ROOT, 0) ?? [];
    }
}
