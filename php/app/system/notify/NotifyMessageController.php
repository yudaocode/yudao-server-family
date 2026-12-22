<?php

declare(strict_types=1);

namespace app\system\notify;

use app\framework\common\enums\UserType;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use OpenApi\Attributes as OA;
use think\Response;

final class NotifyMessageController
{
    public function __construct(
        private readonly NotifyMessageService $service,
        private readonly YudaoConfig $config,
    ) {}

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(NotifyMessageDO::class)]
    public function getNotifyMessage(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->getNotifyMessage($tenant, $id)?->toRespVO());
    }

    /**
     * NotifyMessagePageReqVO（@Valid）：userId、userType、templateCode、templateType、createTime 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userId', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'userType', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'templateCode', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'templateType', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(NotifyMessageDO::class, page: true)]
    public function getNotifyMessagePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $userId = $binder->long('userId');
        $userType = $binder->int('userType');
        $templateCode = $binder->string('templateCode');
        $templateType = $binder->int('templateType');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        $tenant = WebSecurity::tenantScope($request);
        [$total, $rows] = $this->service->getNotifyMessagePage($tenant, $page, $userId, $userType, $templateCode, $templateType, $createTime);

        return Responses::success(PageResult::of($total, $rows, static fn(NotifyMessageDO $message): array => $message->toRespVO()));
    }

    /**
     * NotifyMessageMyPageReqVO（@Valid）：readStatus、createTime 与分页参数，只查当前管理员的。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[OA\Parameter(name: 'readStatus', in: 'query', required: false, schema: new OA\Schema(type: 'boolean'))]
    #[ResponseVO(NotifyMessageDO::class, page: true)]
    public function getMyNotifyMessagePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $readStatus = $binder->bool('readStatus');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        $tenant = WebSecurity::tenantScope($request);
        [$total, $rows] = $this->service->getMyNotifyMessagePage($tenant, $page, $readStatus, $createTime, self::userId($request), UserType::ADMIN);

        return Responses::success(PageResult::of($total, $rows, static fn(NotifyMessageDO $message): array => $message->toRespVO()));
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function updateNotifyMessageRead(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateNotifyMessageRead($tenant, WebSecurity::operator($request), $ids, self::userId($request), UserType::ADMIN);

        return Responses::success(true);
    }

    #[ResponseVO('bool')]
    public function updateAllNotifyMessageRead(HttpRequest $request): Response
    {
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateAllNotifyMessageRead($tenant, WebSecurity::operator($request), self::userId($request), UserType::ADMIN);

        return Responses::success(true);
    }

    /**
     * `@RequestParam(name = "size", defaultValue = "10") Integer size`。
     */
    #[OA\Parameter(name: 'size', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(NotifyMessageDO::class, list: true)]
    public function getUnreadNotifyMessageList(HttpRequest $request): Response
    {
        $size = $request->parameters()->intOrDefault('size', 10);
        $tenant = WebSecurity::tenantScope($request);
        $list = $this->service->getUnreadNotifyMessageList($tenant, self::userId($request), UserType::ADMIN, $size);

        return Responses::success(array_map(static fn(NotifyMessageDO $message): array => $message->toRespVO(), $list));
    }

    #[ResponseVO('int')]
    public function getUnreadNotifyMessageCount(HttpRequest $request): Response
    {
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->getUnreadNotifyMessageCount($tenant, self::userId($request), UserType::ADMIN));
    }

    private static function userId(HttpRequest $request): int
    {
        $user = WebSecurity::loginUser($request);
        assert($user !== null);

        return $user->id;
    }
}
