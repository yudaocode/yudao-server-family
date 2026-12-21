<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\operatelog\OperateLogRequest;
use app\framework\web\ClientInfo;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use app\system\social\SocialUserBindReqVO;
use OpenApi\Attributes as OA;
use think\Response;

#[OA\Schema(schema: 'AuthLoginReqVO', required: ['username', 'password'], properties: [
    new OA\Property(property: 'username', type: 'string', maxLength: 30, minLength: 4, pattern: '^[a-zA-Z0-9]+$'),
    new OA\Property(property: 'password', type: 'string', format: 'password', writeOnly: true, maxLength: 16, minLength: 4),
    new OA\Property(property: 'captchaVerification', description: '启用验证码时必填', type: 'string'),
    new OA\Property(property: 'socialType', type: 'integer'),
    new OA\Property(property: 'socialCode', type: 'string'),
    new OA\Property(property: 'socialState', type: 'string'),
], type: 'object')]
#[OA\Schema(schema: 'AuthLoginResult', required: ['code', 'data', 'msg'], properties: [
    new OA\Property(property: 'code', type: 'integer'),
    new OA\Property(property: 'data', properties: [
        new OA\Property(property: 'userId', type: ['integer', 'string']),
        new OA\Property(property: 'accessToken', type: 'string'),
        new OA\Property(property: 'refreshToken', type: 'string'),
        new OA\Property(property: 'expiresTime', type: 'integer', format: 'int64'),
    ], type: ['object', 'null']),
    new OA\Property(property: 'msg', type: 'string'),
], type: 'object')]
#[OA\Schema(schema: 'AuthPermissionResult', required: ['code', 'data', 'msg'], properties: [
    new OA\Property(property: 'code', type: 'integer'),
    new OA\Property(property: 'data', properties: [
        new OA\Property(property: 'user', type: 'object'),
        new OA\Property(property: 'roles', type: 'array', items: new OA\Items(type: 'string')),
        new OA\Property(property: 'permissions', type: 'array', items: new OA\Items(type: 'string')),
        new OA\Property(property: 'menus', type: 'array', items: new OA\Items(type: 'object')),
    ], type: ['object', 'null']),
    new OA\Property(property: 'msg', type: 'string'),
], type: 'object')]
#[OA\Schema(schema: 'BooleanResult', required: ['code', 'data', 'msg'], properties: [
    new OA\Property(property: 'code', type: 'integer'),
    new OA\Property(property: 'data', type: ['boolean', 'null']),
    new OA\Property(property: 'msg', type: 'string'),
], type: 'object')]
final class AuthController
{
    public function __construct(private readonly AuthService $service) {}

    /**
     * 使用账号密码登录（@PermitAll）。
     */
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(ref: '#/components/schemas/AuthLoginReqVO')))]
    #[OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(ref: '#/components/schemas/AuthLoginResult')))]
    public function login(HttpRequest $request): Response
    {
        $req = AuthLoginReqVO::fromJson($request->jsonBody());
        $scope = WebSecurity::tenantScope($request);

        return Responses::success($this->service->login($scope, self::clientOf($request), $req));
    }

    /**
     * 登出系统，令牌不存在也返回 true（@PermitAll）。令牌取自 Authorization 请求头，或 token 参数。
     */
    #[OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(ref: '#/components/schemas/BooleanResult')))]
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
    #[OA\Parameter(name: 'refreshToken', in: 'query', required: true, schema: new OA\Schema(type: 'string'))]
    #[OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(ref: '#/components/schemas/AuthLoginResult')))]
    public function refreshToken(HttpRequest $request): Response
    {
        $refreshToken = $request->parameters()->requiredString('refreshToken');
        $scope = WebSecurity::tenantScope($request);

        return Responses::success($this->service->refreshToken($scope, self::clientOf($request), $refreshToken));
    }

    /**
     * 社交授权的跳转地址（@PermitAll）：type、redirectUri 都必填，只用本租户管理员类型、已启用的社交客户端。
     */
    #[OA\Parameter(name: 'type', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'redirectUri', in: 'query', required: true, schema: new OA\Schema(type: 'string'))]
    public function socialAuthRedirect(HttpRequest $request): Response
    {
        $params = $request->parameters();
        $type = $params->requiredInt('type');
        $redirectUri = $params->requiredString('redirectUri');
        $scope = WebSecurity::tenantScope($request);

        return Responses::success($this->service->socialAuthRedirect($scope, $type, $redirectUri));
    }

    /**
     * 社交快捷登录，使用 code 授权码（@PermitAll）。
     */
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(type: 'object')))]
    #[OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(ref: '#/components/schemas/AuthLoginResult')))]
    public function socialLogin(HttpRequest $request): Response
    {
        $req = SocialUserBindReqVO::fromJson($request->jsonBody());
        $scope = WebSecurity::tenantScope($request);

        return Responses::success($this->service->socialLogin($scope, self::clientOf($request), $req));
    }

    /**
     * 注册用户（@PermitAll）。
     */
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(type: 'object')))]
    #[OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(ref: '#/components/schemas/AuthLoginResult')))]
    public function register(HttpRequest $request): Response
    {
        $req = AuthRegisterReqVO::fromJson($request->jsonBody());
        $scope = WebSecurity::tenantScope($request);

        return Responses::success($this->service->register($scope, WebSecurity::dataPermission($request), self::clientOf($request), $req));
    }

    /**
     * 生成扫码登录二维码（@PermitAll，API 日志不记请求与响应）。
     */
    public function createAuthQrcode(HttpRequest $request): Response
    {
        return Responses::success($this->service->createAuthQrcode(WebSecurity::tenantScope($request)));
    }

    /**
     * 手机确认扫码登录，要求登录。
     */
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(type: 'object')))]
    #[OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(ref: '#/components/schemas/BooleanResult')))]
    public function confirmAuthQrcode(HttpRequest $request): Response
    {
        $req = AuthQrcodeConfirmReqVO::fromJson($request->jsonBody());
        $scope = WebSecurity::tenantScope($request);
        $user = WebSecurity::loginUser($request);
        assert($user !== null);
        $this->service->confirmAuthQrcode($scope, $req->qrcodeId, $user->id);

        return Responses::success(true);
    }

    /**
     * 电脑轮询领取扫码登录结果（@PermitAll，API 日志不记请求与响应）。
     */
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(type: 'object')))]
    public function qrcodeLogin(HttpRequest $request): Response
    {
        $req = AuthQrcodePollReqVO::fromJson($request->jsonBody());
        $scope = WebSecurity::tenantScope($request);

        return Responses::success($this->service->qrcodeLogin($scope, self::clientOf($request), $req));
    }

    /**
     * 发送手机验证码（@PermitAll）。
     */
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(type: 'object')))]
    #[OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(ref: '#/components/schemas/BooleanResult')))]
    public function sendLoginSmsCode(HttpRequest $request): Response
    {
        $req = AuthSmsSendReqVO::fromJson($request->jsonBody());
        $this->service->sendSmsCode(WebSecurity::tenantScope($request), self::clientOf($request), $req);

        return Responses::success(true);
    }

    /**
     * 使用短信验证码登录（@PermitAll）。
     */
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(type: 'object')))]
    #[OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(ref: '#/components/schemas/AuthLoginResult')))]
    public function smsLogin(HttpRequest $request): Response
    {
        $req = AuthSmsLoginReqVO::fromJson($request->jsonBody());
        $scope = WebSecurity::tenantScope($request);

        return Responses::success($this->service->smsLogin($scope, self::clientOf($request), $req));
    }

    /**
     * 通过短信验证码重置密码（@PermitAll）。
     */
    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(type: 'object')))]
    #[OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(ref: '#/components/schemas/BooleanResult')))]
    public function resetPassword(HttpRequest $request): Response
    {
        $req = AuthResetPasswordReqVO::fromJson($request->jsonBody());
        $this->service->resetPassword(WebSecurity::tenantScope($request), self::clientOf($request), OperateLogRequest::of($request), $req);

        return Responses::success(true);
    }

    /**
     * 获取登录用户的权限信息，用户不存在时 data 为 null。
     */
    #[OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(ref: '#/components/schemas/AuthPermissionResult')))]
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
