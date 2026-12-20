<?php

declare(strict_types=1);

namespace app\system\notify;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\security\LoginUser;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class NotifyMessageController
{
    public function __construct(
        private readonly NotifyMessageService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function getNotifyMessage(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->getNotifyMessage($tenant, $id)?->toRespVO());
    }

    /**
     * NotifyMessagePageReqVO（@Valid）：userId、userType、templateCode、templateType、createTime 与分页参数。
     */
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
    public function getMyNotifyMessagePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $readStatus = $binder->bool('readStatus');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        $tenant = WebSecurity::tenantScope($request);
        [$total, $rows] = $this->service->getMyNotifyMessagePage($tenant, $page, $readStatus, $createTime, self::userId($request), LoginUser::USER_TYPE_ADMIN);

        return Responses::success(PageResult::of($total, $rows, static fn(NotifyMessageDO $message): array => $message->toRespVO()));
    }

    public function updateNotifyMessageRead(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateNotifyMessageRead($tenant, WebSecurity::operator($request), $ids->values, self::userId($request), LoginUser::USER_TYPE_ADMIN);

        return Responses::success(true);
    }

    public function updateAllNotifyMessageRead(HttpRequest $request): Response
    {
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updateAllNotifyMessageRead($tenant, WebSecurity::operator($request), self::userId($request), LoginUser::USER_TYPE_ADMIN);

        return Responses::success(true);
    }

    /**
     * `@RequestParam(name = "size", defaultValue = "10") Integer size`。
     */
    public function getUnreadNotifyMessageList(HttpRequest $request): Response
    {
        $size = $request->parameters()->intOrDefault('size', 10);
        $tenant = WebSecurity::tenantScope($request);
        $list = $this->service->getUnreadNotifyMessageList($tenant, self::userId($request), LoginUser::USER_TYPE_ADMIN, $size);

        return Responses::success(array_map(static fn(NotifyMessageDO $message): array => $message->toRespVO(), $list));
    }

    public function getUnreadNotifyMessageCount(HttpRequest $request): Response
    {
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->getUnreadNotifyMessageCount($tenant, self::userId($request), LoginUser::USER_TYPE_ADMIN));
    }

    private static function userId(HttpRequest $request): int
    {
        $user = WebSecurity::loginUser($request);
        assert($user !== null);

        return $user->id;
    }
}
