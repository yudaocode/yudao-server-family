<?php

declare(strict_types=1);

namespace app\system\logger;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class LoginLogController
{
    public function __construct(
        private readonly LoginLogService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function getLoginLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');

        return Responses::success($this->service->getLoginLog(WebSecurity::tenantScope($request), $id));
    }

    /**
     * `@Valid LoginLogPageReqVO`。
     */
    public function pageLoginLog(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $userIp = $binder->string('userIp');
        $username = $binder->string('username');
        $status = $binder->bool('status');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        [$total, $rows] = $this->service->getLoginLogPage(
            WebSecurity::tenantScope($request),
            $page,
            $userIp,
            $username,
            $status,
            $createTime,
        );

        return Responses::success(PageResult::of($total, $rows, static fn(array $row): array => $row));
    }
}
