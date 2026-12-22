<?php

declare(strict_types=1);

namespace app\system\permission\role;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\dict\DictLookup;
use app\framework\excel\Cell;
use app\framework\excel\DictConvert;
use app\framework\excel\ExcelResponses;
use app\framework\excel\Sheet;
use app\framework\operatelog\OperateLogRequest;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\PageParam;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\system\enums\DictTypes;
use OpenApi\Attributes as OA;
use think\Response;

final class RoleController
{
    public function __construct(
        private readonly RoleService $service,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    #[RequestVO(RoleSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createRole(HttpRequest $request): Response
    {
        $req = RoleSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->createAdminRole(OperateLogRequest::of($request), $tenant, $req));
    }

    #[RequestVO(RoleSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateRole(HttpRequest $request): Response
    {
        $req = RoleSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateRole(OperateLogRequest::of($request), $tenant, $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteRole(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteRole(OperateLogRequest::of($request), $tenant, $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteRoleList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteRoleList(WebSecurity::operator($request), $tenant, $ids);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(RoleDO::class)]
    public function getRole(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');

        return Responses::success($this->service->getRole(WebSecurity::tenantScope($request), $id)?->toRespVO());
    }

    /**
     * RolePageReqVO 没有 @Valid：分页参数不校验（负数、空值按分页插件处理）。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'code', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(RoleDO::class, page: true)]
    public function getRolePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(false);
        $name = $binder->string('name');
        $code = $binder->string('code');
        $status = $binder->int('status');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        [$total, $rows] = $this->service->getRolePage(WebSecurity::tenantScope($request), $page, $name, $code, $status, $createTime);

        return Responses::success(PageResult::of($total, $rows, static fn(RoleDO $role): array => $role->toRespVO()));
    }

    #[ResponseVO(RoleDO::class, list: true)]
    public function getSimpleRoleList(HttpRequest $request): Response
    {
        $rows = $this->service->getSimpleRoleList(WebSecurity::tenantScope($request));

        return Responses::success(array_map(static fn(RoleDO $role): array => $role->toRespVO(), $rows));
    }

    /**
     * RoleController#export：角色数据.xls，工作表「数据」；与分页接口不同，导出的 RolePageReqVO 带 @Validated，分页参数要校验；
     * pageSize 取 PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'code', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function export(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
        $name = $binder->string('name');
        $code = $binder->string('code');
        $status = $binder->int('status');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        [, $rows] = $this->service->getRolePage(WebSecurity::tenantScope($request), new PageParam(1, PageParam::PAGE_SIZE_NONE), $name, $code, $status, $createTime);
        $sheet = new Sheet('数据', ['角色序号', '角色名称', '角色标志', '角色排序', '角色状态', '数据范围']);
        foreach ($rows as $role) {
            $sheet->add(
                Cell::long($role->id),
                Cell::text($role->name),
                Cell::text($role->code),
                Cell::int($role->sort),
                DictConvert::cell($this->dicts, DictTypes::COMMON_STATUS, $role->status),
                DictConvert::cell($this->dicts, DictTypes::DATA_SCOPE, $role->dataScope),
            );
        }

        return ExcelResponses::write('角色数据.xls', $sheet);
    }
}
