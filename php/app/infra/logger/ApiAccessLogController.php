<?php

declare(strict_types=1);

namespace app\infra\logger;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\dict\DictLookup;
use app\framework\excel\DictConvert;
use app\framework\excel\ExcelResponses;
use app\framework\excel\MixedCells;
use app\framework\excel\Sheet;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\PageParam;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\infra\enums\DictTypes;
use OpenApi\Attributes as OA;
use think\Response;

final class ApiAccessLogController
{
    public function __construct(
        private readonly ApiLogService $service,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(ApiLogService::class, 'accessRespVO')]
    public function getApiAccessLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');

        return Responses::success($this->service->getApiAccessLog(WebSecurity::tenantScope($request), $id));
    }

    /**
     * `@Valid ApiAccessLogPageReqVO`。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userType', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'applicationName', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'requestUrl', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'beginTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[OA\Parameter(name: 'duration', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'resultCode', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(ApiLogService::class, 'accessRespVO', page: true)]
    public function getApiAccessLogPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $userId = $binder->long('userId');
        $userType = $binder->int('userType');
        $applicationName = $binder->string('applicationName');
        $requestUrl = $binder->string('requestUrl');
        $beginTime = $binder->timeRange('beginTime');
        $duration = $binder->int('duration');
        $resultCode = $binder->int('resultCode');
        $binder->check();
        [$total, $rows] = $this->service->getApiAccessLogPage(
            WebSecurity::tenantScope($request),
            $page,
            $userId,
            $userType,
            $applicationName,
            $requestUrl,
            $beginTime,
            $duration,
            $resultCode,
        );

        return Responses::success(PageResult::of($total, $rows, static fn(array $row): array => $row));
    }

    /**
     * ApiAccessLogController#exportApiAccessLogExcel：API 访问日志.xls，工作表「数据」；`@Valid ApiAccessLogPageReqVO`，
     * pageSize 取 PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userType', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'applicationName', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'requestUrl', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'beginTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[OA\Parameter(name: 'duration', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'resultCode', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function exportApiAccessLogExcel(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
        $userId = $binder->long('userId');
        $userType = $binder->int('userType');
        $applicationName = $binder->string('applicationName');
        $requestUrl = $binder->string('requestUrl');
        $beginTime = $binder->timeRange('beginTime');
        $duration = $binder->int('duration');
        $resultCode = $binder->int('resultCode');
        $binder->check();
        [, $rows] = $this->service->getApiAccessLogPage(
            WebSecurity::tenantScope($request),
            new PageParam(1, PageParam::PAGE_SIZE_NONE),
            $userId,
            $userType,
            $applicationName,
            $requestUrl,
            $beginTime,
            $duration,
            $resultCode,
        );
        $sheet = new Sheet('数据', [
            '日志主键', '链路追踪编号', '用户编号', '用户类型', '应用名', '请求方法名', '请求地址', '请求参数', '响应结果', '用户 IP',
            '浏览器 UA', '操作模块', '操作名', '操作分类', '开始请求时间', '结束请求时间', '执行时长', '结果码', '结果提示',
        ]);
        foreach ($rows as $row) {
            $sheet->add(
                MixedCells::long($row['id']),
                MixedCells::text($row['traceId']),
                MixedCells::long($row['userId']),
                DictConvert::cell($this->dicts, DictTypes::USER_TYPE, MixedCells::dictValue($row['userType'])),
                MixedCells::text($row['applicationName']),
                MixedCells::text($row['requestMethod']),
                MixedCells::text($row['requestUrl']),
                MixedCells::text($row['requestParams']),
                MixedCells::text($row['responseBody']),
                MixedCells::text($row['userIp']),
                MixedCells::text($row['userAgent']),
                MixedCells::text($row['operateModule']),
                MixedCells::text($row['operateName']),
                DictConvert::cell($this->dicts, DictTypes::OPERATE_TYPE, MixedCells::dictValue($row['operateType'])),
                MixedCells::dateTime($row['beginTime']),
                MixedCells::dateTime($row['endTime']),
                MixedCells::int($row['duration']),
                MixedCells::int($row['resultCode']),
                MixedCells::text($row['resultMsg']),
            );
        }

        return ExcelResponses::write('API 访问日志.xls', $sheet);
    }
}
