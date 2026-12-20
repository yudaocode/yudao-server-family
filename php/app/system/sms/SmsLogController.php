<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class SmsLogController
{
    public function __construct(
        private readonly SmsSendService $service,
        private readonly YudaoConfig $config,
    ) {}

    /**
     * SmsLogPageReqVO（@Valid）：channelId、templateId、mobile、sendStatus、sendTime、receiveStatus、receiveTime 与分页参数。
     */
    public function getSmsLogPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $filter = [
            'channelId' => $binder->long('channelId'),
            'templateId' => $binder->long('templateId'),
            'mobile' => $binder->string('mobile'),
            'sendStatus' => $binder->int('sendStatus'),
            'sendTime' => $binder->timeRange('sendTime', QueryBinder::FORMAT_FIRST),
            'receiveStatus' => $binder->int('receiveStatus'),
            'receiveTime' => $binder->timeRange('receiveTime', QueryBinder::FORMAT_FIRST),
        ];
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getSmsLogPage($page, $filter);

        return Responses::success(PageResult::of($total, $rows, static fn(SmsLogDO $log): array => $log->toRespVO()));
    }

    public function getSmsLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getSmsLog($id)?->toRespVO());
    }
}
