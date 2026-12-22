<?php

declare(strict_types=1);

namespace app\system\dict;

use app\framework\common\exception\ServiceException;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\dict\DictLookup;
use app\framework\excel\Cell;
use app\framework\excel\DictConvert;
use app\framework\excel\ExcelResponses;
use app\framework\excel\Sheet;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\PageParam;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\Validation;
use app\framework\web\WebSecurity;
use app\system\enums\DictTypes;
use OpenApi\Attributes as OA;
use think\Response;

/**
 * system_dict_type 不带租户，这里只判定权限码（WebSecurity::authorize），不取租户作用域。
 */
final class DictTypeController
{
    public function __construct(
        private readonly DictTypeService $service,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    #[RequestVO(DictTypeSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createDictType(HttpRequest $request): Response
    {
        $req = DictTypeSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createDictType(WebSecurity::operator($request), $req));
    }

    #[RequestVO(DictTypeSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateDictType(HttpRequest $request): Response
    {
        $req = DictTypeSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateDictType(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteDictType(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteDictType($id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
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
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'type', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(DictTypeDO::class, page: true)]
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

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(DictTypeDO::class)]
    public function getDictType(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getDictType($id)?->toRespVO());
    }

    #[ResponseVO(DictTypeDO::class, 'toSimpleRespVO', list: true)]
    public function getSimpleDictTypeList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);

        return Responses::success(array_map(static fn(DictTypeDO $type): array => $type->toSimpleRespVO(), $this->service->getDictTypeList()));
    }

    /**
     * 字典类型.xls，工作表「数据」；DictTypePageReqVO（@Valid），pageSize 取 PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'type', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function exportDictType(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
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
        [, $rows] = $this->service->getDictTypePage(new PageParam(1, PageParam::PAGE_SIZE_NONE), $name, $type, $status, $createTime);
        $sheet = new Sheet('数据', ['字典主键', '字典名称', '字典类型', '状态']);
        foreach ($rows as $dictType) {
            $sheet->add(
                Cell::long($dictType->id),
                Cell::text($dictType->name),
                Cell::text($dictType->type),
                DictConvert::cell($this->dicts, DictTypes::COMMON_STATUS, $dictType->status),
            );
        }

        return ExcelResponses::write('字典类型.xls', $sheet);
    }
}
