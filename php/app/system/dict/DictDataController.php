<?php

declare(strict_types=1);

namespace app\system\dict;

use app\framework\common\enums\CommonStatus;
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
 * system_dict_data 不带租户，这里只判定权限码（WebSecurity::authorize），不取租户作用域。
 */
final class DictDataController
{
    public function __construct(
        private readonly DictDataService $service,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    #[RequestVO(DictDataSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createDictData(HttpRequest $request): Response
    {
        $req = DictDataSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createDictData(WebSecurity::operator($request), $req));
    }

    #[RequestVO(DictDataSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateDictData(HttpRequest $request): Response
    {
        $req = DictDataSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateDictData(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteDictData(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteDictData(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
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
    #[ResponseVO(DictDataDO::class, 'toSimpleRespVO', list: true)]
    public function getSimpleDictDataList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);
        $rows = $this->service->getDictDataList(CommonStatus::ENABLE, null);

        return Responses::success(array_map(static fn(DictDataDO $data): array => $data->toSimpleRespVO(), $rows));
    }

    /** AppDictDataController#getDictDataListByType：仅返回已开启的字典数据。 */
    #[OA\Parameter(name: 'type', in: 'query', required: true, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO('list<array{id: int, label: string, value: string, dictType: string}>')]
    public function getDictDataListByType(HttpRequest $request): Response
    {
        $type = $request->parameters()->requiredString('type');
        $rows = $this->service->getDictDataList(CommonStatus::ENABLE, $type);

        return Responses::success(array_map(static fn(DictDataDO $data): array => [
            'id' => $data->id,
            'label' => $data->label,
            'value' => $data->value,
            'dictType' => $data->dictType,
        ], $rows));
    }

    /**
     * DictDataPageReqVO（@Valid）：label、dictType（@Size 100）、status（@InEnum）与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'label', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'dictType', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(DictDataDO::class, page: true)]
    public function getDictTypePage(HttpRequest $request): Response
    {
        [$page, $label, $dictType, $status] = $this->bindPage($request);
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getDictDataPage($page, $label, $dictType, $status);

        return Responses::success(PageResult::of($total, $rows, static fn(DictDataDO $data): array => $data->toRespVO()));
    }

    /**
     * DictDataController#export：字典数据.xls，工作表「数据」；DictDataPageReqVO（@Valid），pageSize 取 PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'label', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'dictType', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function export(HttpRequest $request): Response
    {
        [, $label, $dictType, $status] = $this->bindPage($request);
        WebSecurity::authorize($request);
        [, $rows] = $this->service->getDictDataPage(new PageParam(1, PageParam::PAGE_SIZE_NONE), $label, $dictType, $status);
        $sheet = new Sheet('数据', ['字典编码', '字典排序', '字典标签', '字典键值', '字典类型', '状态']);
        foreach ($rows as $data) {
            $sheet->add(
                Cell::long($data->id),
                Cell::int($data->sort),
                Cell::text($data->label),
                Cell::text($data->value),
                Cell::text($data->dictType),
                DictConvert::cell($this->dicts, DictTypes::COMMON_STATUS, $data->status),
            );
        }

        return ExcelResponses::write('字典数据.xls', $sheet);
    }

    /**
     * DictDataPageReqVO（@Valid）的绑定与校验。
     *
     * @return array{0: PageParam, 1: ?string, 2: ?string, 3: ?int}
     */
    private function bindPage(HttpRequest $request): array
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

        return [$page, $label, $dictType, $status];
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(DictDataDO::class)]
    public function getDictData(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getDictData($id)?->toRespVO());
    }
}
