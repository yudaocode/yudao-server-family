<?php

declare(strict_types=1);

namespace app\system\dict;

use app\framework\common\exception\ServiceException;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\Validation;
use app\framework\web\WebSecurity;
use think\Response;

/**
 * system_dict_type 不带租户，这里只判定权限码（WebSecurity::authorize），不取租户作用域。
 */
final class DictTypeController
{
    public function __construct(
        private readonly DictTypeService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function createDictType(HttpRequest $request): Response
    {
        $req = DictTypeSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createDictType(WebSecurity::operator($request), $req));
    }

    public function updateDictType(HttpRequest $request): Response
    {
        $req = DictTypeSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateDictType(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    public function deleteDictType(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteDictType($id);

        return Responses::success(true);
    }

    public function deleteDictTypeList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteDictTypeList($ids);

        return Responses::success(true);
    }

    /**
     * DictTypePageReqVO（@Valid）：name、type（@Size 100）、status、createTime 与分页参数。
     */
    public function pageDictTypes(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $name = $binder->string('name');
        $type = $binder->string('type');
        $status = $binder->int('status');
        $createTime = $binder->timeRange('createTime', QueryBinder::FORMAT_FIRST);
        $binder->validate(static function () use ($type): void {
            if ($type !== null && Validation::utf16Length($type) > 100) {
                throw ServiceException::invalidParam('字典类型类型长度不能超过100个字符');
            }
        });
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getDictTypePage($page, $name, $type, $status, $createTime);

        return Responses::success(PageResult::of($total, $rows, static fn(DictTypeDO $type): array => $type->toRespVO()));
    }

    public function getDictType(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getDictType($id)?->toRespVO());
    }

    public function getSimpleDictTypeList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);

        return Responses::success(array_map(static fn(DictTypeDO $type): array => $type->toSimpleRespVO(), $this->service->getDictTypeList()));
    }
}
