<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\common\enums\CommonStatus;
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

/**
 * 租户套餐表是 @TenantIgnore：取完参数后只判定权限码，不取租户作用域。
 */
final class TenantPackageController
{
    public function __construct(
        private readonly TenantManageService $service,
        private readonly YudaoConfig $config,
    ) {}

    #[RequestVO(TenantPackageSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createTenantPackage(HttpRequest $request): Response
    {
        $req = TenantPackageSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createTenantPackage(WebSecurity::operator($request), $req));
    }

    #[RequestVO(TenantPackageSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateTenantPackage(HttpRequest $request): Response
    {
        $req = TenantPackageSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateTenantPackage(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteTenantPackage(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteTenantPackage(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteTenantPackageList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteTenantPackageList(WebSecurity::operator($request), $ids);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(TenantPackageDO::class)]
    public function getTenantPackage(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getTenantPackage($id)?->toRespVO());
    }

    /**
     * TenantPackagePageReqVO 带 @Valid：分页参数校验。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'remark', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(TenantPackageDO::class, page: true)]
    public function getTenantPackagePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $name = $binder->string('name');
        $status = $binder->int('status');
        $remark = $binder->string('remark');
        $createTime = $binder->timeRange('createTime', QueryBinder::FORMAT_FIRST);
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getTenantPackagePage($page, $name, $status, $remark, $createTime);

        return Responses::success(PageResult::of($total, $rows, static fn(TenantPackageDO $package): array => $package->toRespVO()));
    }

    #[ResponseVO(TenantPackageDO::class, 'toSimpleRespVO', list: true)]
    public function getTenantPackageSimpleList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);

        return Responses::success(array_map(
            static fn(TenantPackageDO $package): array => $package->toSimpleRespVO(),
            $this->service->getTenantPackageListByStatus(CommonStatus::ENABLE),
        ));
    }
}
