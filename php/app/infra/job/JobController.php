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
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\infra\enums\DictTypes;
use OpenApi\Attributes as OA;
use think\Response;

final class JobController
{
    public function __construct(
        private readonly JobService $service,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    #[RequestVO(JobSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createJob(HttpRequest $request): Response
    {
        $req = JobSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createJob(WebSecurity::operator($request), $req));
    }

    #[RequestVO(JobSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateJob(HttpRequest $request): Response
    {
        $req = JobSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateJob(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'status', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function updateJobStatus(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $status = $request->parameters()->requiredInt('status');
        WebSecurity::authorize($request);
        $this->service->updateJobStatus(WebSecurity::operator($request), $id, $status);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteJob(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteJob(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteJobList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteJobList(WebSecurity::operator($request), $ids);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function triggerJob(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->triggerJob($id);

        return Responses::success(true);
    }

    #[ResponseVO('bool')]
    public function syncJob(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);
        $this->service->syncJob();

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(JobDO::class)]
    public function getJob(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getJob($id)?->toRespVO());
    }

    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'handlerName', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO(JobDO::class, page: true)]
    public function getJobPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $name = $binder->string('name');
        $status = $binder->int('status');
        $handlerName = $binder->string('handlerName');
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getJobPage($page, $name, $status, $handlerName);

        return Responses::success(PageResult::of($total, $rows, static fn(JobDO $job): array => $job->toRespVO()));
    }

    /**
     * JobController#exportJobExcel：定时任务.xls，工作表「数据」；JobPageReqVO（@Valid），pageSize 取 PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'handlerName', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function exportJobExcel(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
        $name = $binder->string('name');
        $status = $binder->int('status');
        $handlerName = $binder->string('handlerName');
        $binder->check();
        WebSecurity::authorize($request);
        [, $rows] = $this->service->getJobPage(new PageParam(1, PageParam::PAGE_SIZE_NONE), $name, $status, $handlerName);
        $sheet = new Sheet('数据', ['任务编号', '任务名称', '任务状态', '处理器的名字', '处理器的参数', 'CRON 表达式', '监控超时时间', '创建时间']);
        foreach ($rows as $job) {
            $sheet->add(
                Cell::long($job->id),
                Cell::text($job->name),
                DictConvert::cell($this->dicts, DictTypes::JOB_STATUS, $job->status),
                Cell::text($job->handlerName),
                Cell::text($job->handlerParam),
                Cell::text($job->cronExpression),
                Cell::int($job->monitorTimeout),
                Cell::dateTime($job->createTime),
            );
        }

        return ExcelResponses::write('定时任务.xls', $sheet);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'count', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('list<\DateTimeImmutable>')]
    public function getJobNextTimes(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $count = $request->parameters()->intOrDefault('count', 5);
        WebSecurity::authorize($request);

        return Responses::success($this->service->getJobNextTimes($id, $count));
    }
}
