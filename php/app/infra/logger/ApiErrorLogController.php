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

final class ApiErrorLogController
{
    public function __construct(
        private readonly ApiLogService $service,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    /**
     * `@RequestParam("id") Long id, @RequestParam("processStatus") Integer processStatus`（查询串或表单体）。
     */
    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'processStatus', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function updateApiErrorLogProcess(HttpRequest $request): Response
    {
        $params = $request->parameters();
        $id = $params->requiredLong('id');
        $processStatus = $params->requiredInt('processStatus');
        $this->service->updateApiErrorLogProcess(WebSecurity::tenantScope($request), $id, $processStatus, WebSecurity::operator($request));

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(ApiLogService::class, 'errorRespVO')]
    public function getApiErrorLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');

        return Responses::success($this->service->getApiErrorLog(WebSecurity::tenantScope($request), $id));
    }

    /**
     * `@Valid ApiErrorLogPageReqVO`。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userType', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'applicationName', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'requestUrl', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'exceptionTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[OA\Parameter(name: 'processStatus', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(ApiLogService::class, 'errorRespVO', page: true)]
    public function getApiErrorLogPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $userId = $binder->long('userId');
        $userType = $binder->int('userType');
        $applicationName = $binder->string('applicationName');
        $requestUrl = $binder->string('requestUrl');
        $exceptionTime = $binder->timeRange('exceptionTime', QueryBinder::FORMAT_FIRST);
        $processStatus = $binder->int('processStatus');
        $binder->check();
        [$total, $rows] = $this->service->getApiErrorLogPage(
            WebSecurity::tenantScope($request),
            $page,
            $userId,
            $userType,
            $applicationName,
            $requestUrl,
            $exceptionTime,
            $processStatus,
        );

        return Responses::success(PageResult::of($total, $rows, static fn(array $row): array => $row));
    }

    /**
     * API 错误日志.xls，工作表「数据」；`@Valid ApiErrorLogPageReqVO`，pageSize 取 PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userType', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'applicationName', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'requestUrl', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'exceptionTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[OA\Parameter(name: 'processStatus', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function exportApiErrorLogExcel(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
        $userId = $binder->long('userId');
        $userType = $binder->int('userType');
        $applicationName = $binder->string('applicationName');
        $requestUrl = $binder->string('requestUrl');
        $exceptionTime = $binder->timeRange('exceptionTime', QueryBinder::FORMAT_FIRST);
        $processStatus = $binder->int('processStatus');
        $binder->check();
        [, $rows] = $this->service->getApiErrorLogPage(
            WebSecurity::tenantScope($request),
            new PageParam(1, PageParam::PAGE_SIZE_NONE),
            $userId,
            $userType,
            $applicationName,
            $requestUrl,
            $exceptionTime,
            $processStatus,
        );
        $sheet = new Sheet('数据', [
            '编号', '链路追踪编号', '用户编号', '用户类型', '应用名', '请求方法名', '请求地址', '请求参数', '用户 IP', '浏览器 UA',
            '异常发生时间', '异常名', '异常导致的消息', '异常导致的根消息', '异常的栈轨迹', '异常发生的类全名', '异常发生的类文件',
            '异常发生的方法名', '异常发生的方法所在行', '处理状态', '处理时间', '处理用户编号', '创建时间',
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
                MixedCells::text($row['userIp']),
                MixedCells::text($row['userAgent']),
                MixedCells::dateTime($row['exceptionTime']),
                MixedCells::text($row['exceptionName']),
                MixedCells::text($row['exceptionMessage']),
                MixedCells::text($row['exceptionRootCauseMessage']),
                MixedCells::text($row['exceptionStackTrace']),
                MixedCells::text($row['exceptionClassName']),
                MixedCells::text($row['exceptionFileName']),
                MixedCells::text($row['exceptionMethodName']),
                MixedCells::int($row['exceptionLineNumber']),
                DictConvert::cell($this->dicts, DictTypes::API_ERROR_LOG_PROCESS_STATUS, MixedCells::dictValue($row['processStatus'])),
                MixedCells::dateTime($row['processTime']),
                // Java VO 里 processUserId 是 Integer（数值单元格）
                MixedCells::int($row['processUserId']),
                MixedCells::dateTime($row['createTime']),
            );
        }

        return ExcelResponses::write('API 错误日志.xls', $sheet);
    }
}
