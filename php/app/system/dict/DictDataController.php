<?php

declare(strict_types=1);

namespace app\system\dict;

use app\framework\common\enums\CommonStatus;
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
 * system_dict_data 不带租户，这里只判定权限码（WebSecurity::authorize），不取租户作用域。
 */
final class DictDataController
{
    public function __construct(
        private readonly DictDataService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function createDictData(HttpRequest $request): Response
    {
        $req = DictDataSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createDictData(WebSecurity::operator($request), $req));
    }

    public function updateDictData(HttpRequest $request): Response
    {
        $req = DictDataSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateDictData(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    public function deleteDictData(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteDictData(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    public function deleteDictDataList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteDictDataList(WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    /**
     * 开启的字典数据（DictDataController#getSimpleDictDataList），按字典类型、sort 排序。
     */
    public function getSimpleDictDataList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);
        $rows = $this->service->getDictDataList(CommonStatus::ENABLE, null);

        return Responses::success(array_map(static fn(DictDataDO $data): array => $data->toSimpleRespVO(), $rows));
    }

    /**
     * DictDataPageReqVO（@Valid）：label、dictType（@Size 100）、status（@InEnum）与分页参数。
     */
    public function getDictTypePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $label = $binder->string('label');
        $dictType = $binder->string('dictType');
        $status = $binder->int('status');
        $binder->validate(static function () use ($label, $dictType, $status): void {
            if ($label !== null && Validation::utf16Length($label) > 100) {
                throw ServiceException::invalidParam('字典标签长度不能超过100个字符');
            }
            if ($dictType !== null && Validation::utf16Length($dictType) > 100) {
                throw ServiceException::invalidParam('字典类型类型长度不能超过100个字符');
            }
            if ($status !== null && $status !== CommonStatus::ENABLE && $status !== CommonStatus::DISABLE) {
                throw ServiceException::invalidParam('修改状态必须是 [0, 1]');
            }
        });
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getDictDataPage($page, $label, $dictType, $status);

        return Responses::success(PageResult::of($total, $rows, static fn(DictDataDO $data): array => $data->toRespVO()));
    }

    public function getDictData(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getDictData($id)?->toRespVO());
    }
}
