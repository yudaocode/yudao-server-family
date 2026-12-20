<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class MailLogController
{
    public function __construct(
        private readonly MailSendService $service,
        private readonly YudaoConfig $config,
    ) {}

    /**
     * MailLogPageReqVO（@Valid）：userId、userType、toMail、accountId、templateId、sendStatus、sendTime 与分页参数。
     */
    public function getMailLogPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $filter = [
            'userId' => $binder->long('userId'),
            'userType' => $binder->int('userType'),
            'toMail' => $binder->string('toMail'),
            'accountId' => $binder->long('accountId'),
            'templateId' => $binder->long('templateId'),
            'sendStatus' => $binder->int('sendStatus'),
            'sendTime' => $binder->timeRange('sendTime'),
        ];
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getMailLogPage($page, $filter);

        return Responses::success(PageResult::of($total, $rows, static fn(MailLogDO $log): array => $log->toRespVO()));
    }

    public function getMailLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getMailLog($id)?->toRespVO());
    }
}
