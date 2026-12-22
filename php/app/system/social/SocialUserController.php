<?php

declare(strict_types=1);

namespace app\system\social;

use app\framework\common\enums\UserType;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\security\LoginUser;
use app\framework\tenant\TenantScope;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use OpenApi\Attributes as OA;
use think\Response;

final class SocialUserController
{
    public function __construct(
        private readonly SocialUserService $service,
        private readonly YudaoConfig $config,
    ) {}

    /**
     * 个人中心绑定：只向平台换码，不取用社交登录留下的接续记录。
     */
    #[RequestVO(SocialUserBindReqVO::class)]
    #[ResponseVO('bool')]
    public function bindSocialUser(HttpRequest $request): Response
    {
        $req = SocialUserBindReqVO::fromJson($request->jsonBody());
        [$tenant, $user] = self::ownTenant($request);
        $this->service->bindSocialUser($tenant, $user->id, UserType::ADMIN, $req->type, $req->code, $req->state, WebSecurity::operator($request), false);

        return Responses::success(true);
    }

    #[RequestVO(SocialUserUnbindReqVO::class)]
    #[ResponseVO('bool')]
    public function unbindSocialUser(HttpRequest $request): Response
    {
        $req = SocialUserUnbindReqVO::fromJson($request->jsonBody());
        [$tenant, $user] = self::ownTenant($request);
        $this->service->unbindSocialUser($tenant, $user->id, UserType::ADMIN, $req->type, $req->openid);

        return Responses::success(true);
    }

    #[ResponseVO(SocialUserDO::class, 'toBriefRespVO', list: true)]
    public function getSocialUserList(HttpRequest $request): Response
    {
        [$tenant, $user] = self::ownTenant($request);
        $rows = $this->service->getSocialUserList($tenant, $user->id, UserType::ADMIN);

        return Responses::success(array_map(static fn(SocialUserDO $row): array => $row->toBriefRespVO(), $rows));
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(SocialUserDO::class)]
    public function getSocialUser(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->getSocialUser($tenant, $id)?->toRespVO());
    }

    /**
     * SocialUserPageReqVO（@Valid）：type、nickname、openid、createTime 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'type', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'nickname', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'openid', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(SocialUserDO::class, page: true)]
    public function getSocialUserPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $type = $binder->int('type');
        $nickname = $binder->string('nickname');
        $openid = $binder->string('openid');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        $tenant = WebSecurity::tenantScope($request);
        [$total, $rows] = $this->service->getSocialUserPage($tenant, $page, $type, $nickname, $openid, $createTime);

        return Responses::success(PageResult::of($total, $rows, static fn(SocialUserDO $row): array => $row->toRespVO()));
    }

    /**
     * 本人的绑定、解绑与绑定列表按登录用户自己的租户读写，不随 visit-tenant-id 切换（Java 这三个接口不在 ignore-visit-urls
     * 里，访问其它租户时会在目标租户写入或清理本人编号的绑定；同 Go）。
     *
     * @return array{0: TenantScope, 1: LoginUser}
     */
    private static function ownTenant(HttpRequest $request): array
    {
        $tenant = WebSecurity::tenantScope($request);
        $user = WebSecurity::loginUser($request);
        assert($user !== null);

        return [$tenant->isIgnore() ? $tenant : TenantScope::of($user->tenantId), $user];
    }
}
