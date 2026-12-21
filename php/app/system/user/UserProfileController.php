<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use OpenApi\Attributes as OA;
use think\Response;

final class UserProfileController
{
    public function __construct(private readonly AdminUserManageService $service) {}

    public function getUserProfile(HttpRequest $request): Response
    {
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->getUserProfile($tenant, self::loginUserId($request)));
    }

    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(type: 'object')))]
    public function updateUserProfile(HttpRequest $request): Response
    {
        $req = UserProfileUpdateReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateUserProfile($tenant, WebSecurity::dataPermission($request), self::loginUserId($request), $req);

        return Responses::success(true);
    }

    #[OA\RequestBody(required: true, content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(type: 'object')))]
    public function updateUserProfilePassword(HttpRequest $request): Response
    {
        $req = UserProfileUpdatePasswordReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateUserProfilePassword($tenant, WebSecurity::dataPermission($request), self::loginUserId($request), $req);

        return Responses::success(true);
    }

    /**
     * 路由只要求登录，登录用户一定存在。
     */
    private static function loginUserId(HttpRequest $request): int
    {
        return WebSecurity::loginUser($request)->id ?? throw new \LogicException('只需登录的接口没有登录用户');
    }
}
