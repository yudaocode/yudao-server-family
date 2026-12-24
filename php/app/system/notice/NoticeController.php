<?php

declare(strict_types=1);

namespace app\system\notice;

use app\framework\common\enums\UserType;
use app\framework\common\exception\ServiceException;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\json\Json;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\framework\websocket\message_bus\channel\ChannelPublisher;
use app\framework\websocket\message_bus\channel\PushMessage;
use OpenApi\Attributes as OA;
use think\Response;

final class NoticeController
{
    private const string TRANSPORT_WEBSOCKET = 'WEBSOCKET';
    private const string TRANSPORT_SSE = 'SSE';

    public function __construct(
        private readonly NoticeService $service,
        private readonly YudaoConfig $config,
        private readonly ChannelPublisher $publisher,
    ) {}

    #[RequestVO(NoticeSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createNotice(HttpRequest $request): Response
    {
        $req = NoticeSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->createNotice($tenant, WebSecurity::operator($request), $req));
    }

    #[RequestVO(NoticeSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateNotice(HttpRequest $request): Response
    {
        $req = NoticeSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateNotice($tenant, WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteNotice(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteNotice($tenant, WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteNoticeList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deleteNoticeList($tenant, WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    /**
     * NoticePageReqVO（@Validated）：title、status 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'title', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(NoticeDO::class, page: true)]
    public function getNoticePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $title = $binder->string('title');
        $status = $binder->int('status');
        $binder->check();
        $tenant = WebSecurity::tenantScope($request);
        [$total, $rows] = $this->service->getNoticePage($tenant, $page, $title, $status);

        return Responses::success(PageResult::of($total, $rows, static fn(NoticeDO $notice): array => $notice->toRespVO()));
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(NoticeDO::class)]
    public function getNotice(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->getNotice($tenant, $id)?->toRespVO());
    }

    /**
     * NoticeController#push：先查公告（不存在时 Assert.notNull 按系统异常，即使推送方式不合法），再按 transport
     * （默认 WEBSOCKET，区分大小写）经 Channel 发给请求租户的全部管理员。没有事务，查到即发送；对应的
     * WebSocket 或 SSE 关闭时不发送，仍返回 true。发布失败只记日志（尽力交付，php/AGENTS.md 第 7 节）。
     */
    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'transport', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO('bool')]
    public function push(HttpRequest $request): Response
    {
        $params = $request->parameters();
        $id = $params->requiredLong('id');
        $transport = $params->stringOrDefault('transport', self::TRANSPORT_WEBSOCKET);
        $tenant = WebSecurity::tenantScope($request);
        $notice = $this->service->getNotice($tenant, $id);
        if ($notice === null) {
            throw new \RuntimeException('公告不能为空');
        }
        $channel = match ($transport) {
            self::TRANSPORT_SSE => PushMessage::TRANSPORT_SSE,
            self::TRANSPORT_WEBSOCKET => PushMessage::TRANSPORT_WEBSOCKET,
            default => throw ServiceException::raw(400, '推送方式必须是 WEBSOCKET 或 SSE'),
        };
        if ($channel === PushMessage::TRANSPORT_WEBSOCKET ? $this->config->webSocketEnable : $this->config->sseEnable) {
            $this->publisher->publish(PushMessage::create(
                $channel,
                $request->context()->tenantId,
                UserType::ADMIN,
                null,
                'notice-push',
                Json::encode($notice->toPushContent()),
            ));
        }

        return Responses::success(true);
    }
}
