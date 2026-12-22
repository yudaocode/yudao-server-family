<?php

declare(strict_types=1);

namespace app\system\dept;

use app\framework\common\enums\CommonStatus;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use OpenApi\Attributes as OA;
use think\Response;

final class DeptController
{
    public function __construct(
        private readonly DeptService $service,
        private readonly YudaoConfig $config,
    ) {}

    #[RequestVO(DeptSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createDept(HttpRequest $request): Response
    {
        $req = DeptSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->createDept($tenant, WebSecurity::dataPermission($request), WebSecurity::operator($request), $req));
    }

    #[RequestVO(DeptSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateDept(HttpRequest $request): Response
    {
        $req = DeptSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateDept($tenant, WebSecurity::dataPermission($request), WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteDept(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteDept($tenant, WebSecurity::dataPermission($request), WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteDeptList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteDeptList($tenant, WebSecurity::dataPermission($request), WebSecurity::operator($request), $ids);

        return Responses::success(true);
    }

    /**
     * DeptListReqVO 没有 @Valid，按 Spring 数据绑定读取 name、status。
     */
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(DeptDO::class, list: true)]
    public function getDeptList(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $name = $binder->string('name');
        $status = $binder->int('status');
        $binder->check();
        $tenant = WebSecurity::tenantScope($request);
        $rows = $this->service->getDeptList($tenant, WebSecurity::dataPermission($request), $name, $status);

        return Responses::success(array_map(static fn(DeptDO $dept): array => $dept->toRespVO(), $rows));
    }

    #[ResponseVO(DeptDO::class, 'toSimpleRespVO', list: true)]
    public function getSimpleDeptList(HttpRequest $request): Response
    {
        $tenant = WebSecurity::tenantScope($request);
        $rows = $this->service->getDeptList($tenant, WebSecurity::dataPermission($request), null, CommonStatus::ENABLE);

        return Responses::success(array_map(static fn(DeptDO $dept): array => $dept->toSimpleRespVO(), $rows));
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(DeptDO::class)]
    public function getDept(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->getDept($tenant, WebSecurity::dataPermission($request), $id)?->toRespVO());
    }
}
