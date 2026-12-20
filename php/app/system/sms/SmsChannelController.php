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

final class SmsChannelController
{
    public function __construct(
        private readonly SmsChannelService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function createSmsChannel(HttpRequest $request): Response
    {
        $req = SmsChannelSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createSmsChannel(WebSecurity::operator($request), $req));
    }

    public function updateSmsChannel(HttpRequest $request): Response
    {
        $req = SmsChannelSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateSmsChannel(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    public function deleteSmsChannel(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteSmsChannel(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    public function deleteSmsChannelList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        // null 成员匹配不到行
        $this->service->deleteSmsChannelList(WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    public function getSmsChannel(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getSmsChannel($id)?->toRespVO());
    }

    /**
     * SmsChannelPageReqVO（@Valid）：signature、status、createTime 与分页参数。
     */
    public function getSmsChannelPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $status = $binder->int('status');
        $signature = $binder->string('signature');
        $createTime = $binder->timeRange('createTime', QueryBinder::FORMAT_FIRST);
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getSmsChannelPage($page, $signature, $status, $createTime);

        return Responses::success(PageResult::of($total, $rows, static fn(SmsChannelDO $channel): array => $channel->toRespVO()));
    }

    /**
     * 全部渠道（含关闭的），按编号升序，只要求登录。
     */
    public function getSimpleSmsChannelList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);

        return Responses::success(array_map(static fn(SmsChannelDO $channel): array => $channel->toSimpleRespVO(), $this->service->getSmsChannelList()));
    }
}
