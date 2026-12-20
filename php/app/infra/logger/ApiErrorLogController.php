<?php

declare(strict_types=1);

namespace app\infra\logger;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class ApiErrorLogController
{
    public function __construct(
        private readonly ApiLogService $service,
        private readonly YudaoConfig $config,
    ) {}

    /**
     * `@RequestParam("id") Long id, @RequestParam("processStatus") Integer processStatus`（查询串或表单体）。
     */
    public function updateApiErrorLogProcess(HttpRequest $request): Response
    {
        $params = $request->parameters();
        $id = $params->requiredLong('id');
        $processStatus = $params->requiredInt('processStatus');
        $this->service->updateApiErrorLogProcess(WebSecurity::tenantScope($request), $id, $processStatus, WebSecurity::operator($request));

        return Responses::success(true);
    }

    public function getApiErrorLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');

        return Responses::success($this->service->getApiErrorLog(WebSecurity::tenantScope($request), $id));
    }

    /**
     * `@Valid ApiErrorLogPageReqVO`。
     */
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
}
