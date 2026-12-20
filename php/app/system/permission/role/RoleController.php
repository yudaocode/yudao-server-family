<?php

declare(strict_types=1);

namespace app\system\permission\role;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\operatelog\OperateLogRequest;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class RoleController
{
    public function __construct(
        private readonly RoleService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function createRole(HttpRequest $request): Response
    {
        $req = RoleSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->createAdminRole(OperateLogRequest::of($request), $tenant, $req));
    }

    public function updateRole(HttpRequest $request): Response
    {
        $req = RoleSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateRole(OperateLogRequest::of($request), $tenant, $req);

        return Responses::success(true);
    }

    public function deleteRole(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteRole(OperateLogRequest::of($request), $tenant, $id);

        return Responses::success(true);
    }

    public function deleteRoleList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteRoleList(WebSecurity::operator($request), $tenant, $ids);

        return Responses::success(true);
    }

    public function getRole(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');

        return Responses::success($this->service->getRole(WebSecurity::tenantScope($request), $id)?->toRespVO());
    }

    /**
     * RolePageReqVO 没有 @Valid：分页参数不校验（负数、空值按分页插件处理）。
     */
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

    public function getSimpleRoleList(HttpRequest $request): Response
    {
        $rows = $this->service->getSimpleRoleList(WebSecurity::tenantScope($request));

        return Responses::success(array_map(static fn(RoleDO $role): array => $role->toRespVO(), $rows));
    }
}
