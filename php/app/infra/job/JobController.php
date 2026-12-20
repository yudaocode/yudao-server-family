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

final class JobController
{
    public function __construct(
        private readonly JobService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function createJob(HttpRequest $request): Response
    {
        $req = JobSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createJob(WebSecurity::operator($request), $req));
    }

    public function updateJob(HttpRequest $request): Response
    {
        $req = JobSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateJob(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    public function updateJobStatus(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $status = $request->parameters()->requiredInt('status');
        WebSecurity::authorize($request);
        $this->service->updateJobStatus(WebSecurity::operator($request), $id, $status);

        return Responses::success(true);
    }

    public function deleteJob(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteJob(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    public function deleteJobList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteJobList(WebSecurity::operator($request), $ids);

        return Responses::success(true);
    }

    public function triggerJob(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->triggerJob($id);

        return Responses::success(true);
    }

    public function syncJob(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);
        $this->service->syncJob();

        return Responses::success(true);
    }

    public function getJob(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getJob($id)?->toRespVO());
    }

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

    public function getJobNextTimes(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $count = $request->parameters()->intOrDefault('count', 5);
        WebSecurity::authorize($request);

        return Responses::success($this->service->getJobNextTimes($id, $count));
    }
}
