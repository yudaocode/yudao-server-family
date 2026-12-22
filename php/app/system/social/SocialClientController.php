<?php

declare(strict_types=1);

namespace app\system\social;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use OpenApi\Attributes as OA;
use think\Response;

final class SocialClientController
{
    public function __construct(
        private readonly SocialClientService $service,
        private readonly YudaoConfig $config,
    ) {}

    #[RequestVO(SocialClientSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createSocialClient(HttpRequest $request): Response
    {
        $req = SocialClientSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->createSocialClient($tenant, WebSecurity::operator($request), $req));
    }

    #[RequestVO(SocialClientSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateSocialClient(HttpRequest $request): Response
    {
        $req = SocialClientSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateSocialClient($tenant, WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteSocialClient(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteSocialClient($tenant, WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteSocialClientList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        // null 成员匹配不到行
        $this->service->deleteSocialClientList($tenant, WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(SocialClientDO::class)]
    public function getSocialClient(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->getSocialClient($tenant, $id)?->toRespVO());
    }

    /**
     * SocialClientPageReqVO（@Valid）：name、socialType、userType、clientId、status 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'socialType', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userType', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'clientId', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(SocialClientDO::class, page: true)]
    public function getSocialClientPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $name = $binder->string('name');
        $socialType = $binder->int('socialType');
        $userType = $binder->int('userType');
        $clientId = $binder->string('clientId');
        $status = $binder->int('status');
        $binder->check();
        $tenant = WebSecurity::tenantScope($request);
        [$total, $rows] = $this->service->getSocialClientPage($tenant, $page, $name, $socialType, $userType, $clientId, $status);

        return Responses::success(PageResult::of($total, $rows, static fn(SocialClientDO $client): array => $client->toRespVO()));
    }
}
