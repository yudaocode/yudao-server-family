<?php

declare(strict_types=1);

namespace app\system\permission\menu;

use app\framework\common\enums\CommonStatus;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\system\permission\grant\PermissionService;
use OpenApi\Attributes as OA;
use think\Response;

/**
 * MenuController：菜单表忽略租户，增改查只判定权限码；删除与列表要用当前租户（角色菜单授权、套餐菜单范围）。
 */
final class MenuController
{
    public function __construct(
        private readonly MenuService $service,
        private readonly YudaoConfig $config,
    ) {}

    #[RequestVO(MenuSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createMenu(HttpRequest $request): Response
    {
        $req = MenuSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createMenu(WebSecurity::operator($request), $req));
    }

    #[RequestVO(MenuSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateMenu(HttpRequest $request): Response
    {
        $req = MenuSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateMenu(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteMenu(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteMenu(WebSecurity::operator($request), $tenant, $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteMenuList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteMenuList(WebSecurity::operator($request), $tenant, $ids);

        return Responses::success(true);
    }

    /**
     * MenuListReqVO 没有 @Valid，按 Spring 数据绑定读取 name、status。
     */
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(MenuDO::class, list: true)]
    public function getMenuList(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $name = $binder->string('name');
        $status = $binder->int('status');
        $binder->check();
        $rows = $this->service->getMenuListByTenant(WebSecurity::tenantScope($request), WebSecurity::loginUser($request), $name, $status);

        return Responses::success(array_map(static fn(MenuDO $menu): array => $menu->toRespVO(), $rows));
    }

    #[ResponseVO(MenuDO::class, 'toSimpleRespVO', list: true)]
    public function getSimpleMenuList(HttpRequest $request): Response
    {
        $tenant = WebSecurity::tenantScope($request);
        $rows = PermissionService::filterDisableMenus(
            $this->service->getMenuListByTenant($tenant, WebSecurity::loginUser($request), null, CommonStatus::ENABLE),
        );

        return Responses::success(array_map(static fn(MenuDO $menu): array => $menu->toSimpleRespVO(), $rows));
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(MenuDO::class)]
    public function getMenu(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getMenu($id)?->toRespVO());
    }
}
