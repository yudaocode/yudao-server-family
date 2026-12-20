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

final class ApiAccessLogController
{
    public function __construct(
        private readonly ApiLogService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function getApiAccessLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');

        return Responses::success($this->service->getApiAccessLog(WebSecurity::tenantScope($request), $id));
    }

    /**
     * `@Valid ApiAccessLogPageReqVO`。
     */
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
}
