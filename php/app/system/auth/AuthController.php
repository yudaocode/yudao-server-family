<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\operatelog\OperateLogRequest;
use app\framework\web\ClientInfo;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class AuthController
{
    public function __construct(private readonly AuthService $service) {}

    /**
     * 使用账号密码登录（@PermitAll）。
     */
    public function login(HttpRequest $request): Response
    {
        $req = AuthLoginReqVO::fromJson($request->jsonBody());
        $scope = WebSecurity::tenantScope($request);

        return Responses::success($this->service->login($scope, self::clientOf($request), $req));
    }

    /**
     * 登出系统，令牌不存在也返回 true（@PermitAll）。令牌取自 Authorization 请求头，或 token 参数。
     */
    public function logout(HttpRequest $request): Response
    {
        $token = WebSecurity::obtainAuthorization($request);
        if (trim($token) !== '') {
            $this->service->logout(WebSecurity::tenantScope($request), self::clientOf($request), $token);
        }

        return Responses::success(true);
    }

    /**
     * 刷新令牌，refreshToken 可放查询串或表单（@PermitAll）。
     */
    public function refreshToken(HttpRequest $request): Response
    {
        $refreshToken = $request->parameters()->requiredString('refreshToken');
        $scope = WebSecurity::tenantScope($request);

        return Responses::success($this->service->refreshToken($scope, self::clientOf($request), $refreshToken));
    }

    /**
     * 发送手机验证码（@PermitAll）。
     */
    public function sendLoginSmsCode(HttpRequest $request): Response
    {
        $req = AuthSmsSendReqVO::fromJson($request->jsonBody());
        $this->service->sendSmsCode(WebSecurity::tenantScope($request), self::clientOf($request), $req);

        return Responses::success(true);
    }

    /**
     * 使用短信验证码登录（@PermitAll）。
     */
    public function smsLogin(HttpRequest $request): Response
    {
        $req = AuthSmsLoginReqVO::fromJson($request->jsonBody());
        $scope = WebSecurity::tenantScope($request);

        return Responses::success($this->service->smsLogin($scope, self::clientOf($request), $req));
    }

    /**
     * 通过短信验证码重置密码（@PermitAll）。
     */
    public function resetPassword(HttpRequest $request): Response
    {
        $req = AuthResetPasswordReqVO::fromJson($request->jsonBody());
        $this->service->resetPassword(WebSecurity::tenantScope($request), self::clientOf($request), OperateLogRequest::of($request), $req);

        return Responses::success(true);
    }

    /**
     * 获取登录用户的权限信息，用户不存在时 data 为 null。
     */
    public function getPermissionInfo(HttpRequest $request): Response
    {
        $scope = WebSecurity::tenantScope($request);
        $user = WebSecurity::loginUser($request);
        assert($user !== null);

        return Responses::success($this->service->getPermissionInfo($scope, $user->id));
    }

    private static function clientOf(HttpRequest $request): LoginClient
    {
        return new LoginClient(ClientInfo::ip($request), ClientInfo::userAgent($request), WebSecurity::loginUser($request)?->id);
    }
}
