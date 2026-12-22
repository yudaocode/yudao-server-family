<?php

declare(strict_types=1);

namespace app\system\logger;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\excel\ExcelResponses;
use app\framework\excel\MixedCells;
use app\framework\excel\Sheet;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\PageParam;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use OpenApi\Attributes as OA;
use think\Response;

final class OperateLogController
{
    public function __construct(
        private readonly OperateLogService $service,
        private readonly YudaoConfig $config,
    ) {}

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(OperateLogService::class)]
    public function getOperateLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');

        return Responses::success($this->service->getOperateLog(WebSecurity::tenantScope($request), $id));
    }

    /**
     * `@Valid OperateLogPageReqVO`，@TransMethodResult 填 userName。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'bizId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'type', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'subType', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'action', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(OperateLogService::class, page: true)]
    public function pageOperateLog(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $userId = $binder->long('userId');
        $bizId = $binder->long('bizId');
        $type = $binder->string('type');
        $subType = $binder->string('subType');
        $action = $binder->string('action');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        [$total, $rows] = $this->service->getOperateLogPage(
            WebSecurity::tenantScope($request),
            $page,
            $userId,
            $bizId,
            $type,
            $subType,
            $action,
            $createTime,
        );

        return Responses::success(PageResult::of($total, $rows, static fn(array $row): array => $row));
    }

    /**
     * OperateLogController#exportOperateLog：操作日志.xls，工作表「数据列表」；`@Valid OperateLogPageReqVO`，@TransMethodResult
     * 填 userName，pageSize 取 PAGE_SIZE_NONE 查全部。用户类型列没有字典转换器，写数值。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'bizId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'type', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'subType', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'action', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function exportOperateLog(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
        $userId = $binder->long('userId');
        $bizId = $binder->long('bizId');
        $type = $binder->string('type');
        $subType = $binder->string('subType');
        $action = $binder->string('action');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        [, $rows] = $this->service->getOperateLogPage(
            WebSecurity::tenantScope($request),
            new PageParam(1, PageParam::PAGE_SIZE_NONE),
            $userId,
            $bizId,
            $type,
            $subType,
            $action,
            $createTime,
        );
        $sheet = new Sheet('数据列表', ['日志编号', '操作人', '用户类型', '操作模块类型', '操作名', '操作模块业务编号']);
        foreach ($rows as $row) {
            $sheet->add(
                MixedCells::long($row['id']),
                MixedCells::text($row['userName']),
                MixedCells::int($row['userType']),
                MixedCells::text($row['type']),
                MixedCells::text($row['subType']),
                MixedCells::long($row['bizId']),
            );
        }

        return ExcelResponses::write('操作日志.xls', $sheet);
    }
}
