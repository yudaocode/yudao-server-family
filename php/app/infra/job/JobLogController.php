<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class JobLogController
{
    public function __construct(
        private readonly JobLogService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function getJobLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getJobLog($id)?->toRespVO());
    }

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
}
