<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\common\enums\CommonStatus;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class SmsTemplateController
{
    public function __construct(
        private readonly SmsTemplateService $service,
        private readonly SmsSendService $sender,
        private readonly YudaoConfig $config,
    ) {}

    public function createSmsTemplate(HttpRequest $request): Response
    {
        $req = SmsTemplateSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createSmsTemplate(WebSecurity::operator($request), $req));
    }

    public function updateSmsTemplate(HttpRequest $request): Response
    {
        $req = SmsTemplateSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateSmsTemplate(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    public function deleteSmsTemplate(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteSmsTemplate(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    public function deleteSmsTemplateList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteSmsTemplateList(WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    public function getSmsTemplate(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getSmsTemplate($id)?->toRespVO());
    }

    /**
     * SmsTemplatePageReqVO（@Valid）：type、status、code、content、apiTemplateId、channelId、createTime 与分页参数。
     */
    public function getSmsTemplatePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $filter = [
            'type' => $binder->int('type'),
            'status' => $binder->int('status'),
            'code' => $binder->string('code'),
            'content' => $binder->string('content'),
            'apiTemplateId' => $binder->string('apiTemplateId'),
            'channelId' => $binder->long('channelId'),
            'createTime' => $binder->timeRange('createTime', QueryBinder::FORMAT_FIRST),
        ];
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getSmsTemplatePage($page, $filter);

        return Responses::success(PageResult::of($total, $rows, static fn(SmsTemplateDO $template): array => $template->toRespVO()));
    }

    /**
     * 只含开启的模板，按编号升序，只要求登录。
     */
    public function getSimpleSmsTemplateList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);

        return Responses::success(array_map(
            static fn(SmsTemplateDO $template): array => $template->toSimpleRespVO(),
            $this->service->getSmsTemplateListByStatus(CommonStatus::ENABLE),
        ));
    }

    /**
     * SmsTemplateController#sendSms：按管理员发送，userId 为 null。
     */
    public function sendSms(HttpRequest $request): Response
    {
        $req = SmsTemplateSendReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->sender->sendSingleSmsToAdmin(WebSecurity::operator($request), $req->mobile, $req->templateCode, $req->templateParams));
    }
}
