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

final class OperateLogController
{
    public function __construct(
        private readonly OperateLogService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function getOperateLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');

        return Responses::success($this->service->getOperateLog(WebSecurity::tenantScope($request), $id));
    }

    /**
     * `@Valid OperateLogPageReqVO`，@TransMethodResult 填 userName。
     */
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
}
