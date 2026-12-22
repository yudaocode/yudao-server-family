<?php

declare(strict_types=1);

namespace app\infra\job;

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
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\infra\enums\DictTypes;
use OpenApi\Attributes as OA;
use think\Response;

final class JobLogController
{
    public function __construct(
        private readonly JobLogService $service,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(JobLogDO::class)]
    public function getJobLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getJobLog($id)?->toRespVO());
    }

    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'jobId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'handlerName', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'beginTime', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'endTime', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(JobLogDO::class, page: true)]
    public function getJobLogPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $jobId = $binder->long('jobId');
        $handlerName = $binder->string('handlerName');
        $beginTime = $binder->time('beginTime', QueryBinder::FORMAT_FIRST);
        $endTime = $binder->time('endTime', QueryBinder::FORMAT_FIRST);
        $status = $binder->int('status');
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getJobLogPage($page, $jobId, $handlerName, $beginTime, $endTime, $status);

        return Responses::success(PageResult::of($total, $rows, static fn(JobLogDO $log): array => $log->toRespVO()));
    }

    /**
     * 任务日志.xls，工作表「数据」；`@Valid JobLogPageReqVO`，pageSize 取 PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'jobId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'handlerName', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'beginTime', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'endTime', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function exportJobLogExcel(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
        $jobId = $binder->long('jobId');
        $handlerName = $binder->string('handlerName');
        $beginTime = $binder->time('beginTime', QueryBinder::FORMAT_FIRST);
        $endTime = $binder->time('endTime', QueryBinder::FORMAT_FIRST);
        $status = $binder->int('status');
        $binder->check();
        WebSecurity::authorize($request);
        [, $rows] = $this->service->getJobLogPage(new PageParam(1, PageParam::PAGE_SIZE_NONE), $jobId, $handlerName, $beginTime, $endTime, $status);
        $sheet = new Sheet('数据', ['日志编号', '任务编号', '处理器的名字', '处理器的参数', '第几次执行', '开始执行时间', '结束执行时间', '执行时长', '任务状态', '结果数据', '创建时间']);
        foreach ($rows as $log) {
            $sheet->add(
                Cell::long($log->id),
                Cell::long($log->jobId),
                Cell::text($log->handlerName),
                Cell::text($log->handlerParam),
                Cell::int($log->executeIndex),
                Cell::dateTime($log->beginTime),
                Cell::dateTime($log->endTime),
                Cell::int($log->duration),
                DictConvert::cell($this->dicts, DictTypes::JOB_LOG_STATUS, $log->status),
                Cell::text($log->result),
                Cell::dateTime($log->createTime),
            );
        }

        return ExcelResponses::write('任务日志.xls', $sheet);
    }
}
