<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use OpenApi\Attributes as OA;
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
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userType', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'toMail', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'accountId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'templateId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'sendStatus', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'sendTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(MailLogDO::class, page: true)]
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

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(MailLogDO::class)]
    public function getMailLog(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getMailLog($id)?->toRespVO());
    }
}
