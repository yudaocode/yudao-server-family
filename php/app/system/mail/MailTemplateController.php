<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\common\enums\CommonStatus;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class MailTemplateController
{
    public function __construct(
        private readonly MailTemplateService $service,
        private readonly MailSendService $sender,
        private readonly YudaoConfig $config,
    ) {}

    public function createMailTemplate(HttpRequest $request): Response
    {
        $req = MailTemplateSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createMailTemplate(WebSecurity::operator($request), $req));
    }

    public function updateMailTemplate(HttpRequest $request): Response
    {
        $req = MailTemplateSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateMailTemplate(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    public function deleteMailTemplate(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteMailTemplate(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    public function deleteMailTemplateList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteMailTemplateList(WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    public function getMailTemplate(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getMailTemplate($id)?->toRespVO());
    }

    /**
     * MailTemplatePageReqVO（@Valid）：status、code、name、accountId、createTime 与分页参数。
     */
    public function getMailTemplatePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $filter = [
            'status' => $binder->int('status'),
            'code' => $binder->string('code'),
            'name' => $binder->string('name'),
            'accountId' => $binder->long('accountId'),
            'createTime' => $binder->timeRange('createTime'),
        ];
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getMailTemplatePage($page, $filter);

        return Responses::success(PageResult::of($total, $rows, static fn(MailTemplateDO $template): array => $template->toRespVO()));
    }

    /**
     * 只含开启的模板，按编号升序，只要求登录。
     */
    public function getSimpleMailTemplateList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);

        return Responses::success(array_map(
            static fn(MailTemplateDO $template): array => $template->toSimpleRespVO(),
            $this->service->getMailTemplateListByStatus(CommonStatus::ENABLE),
        ));
    }

    /**
     * MailTemplateController#sendMail：按当前管理员发送（getLoginUserId），管理员的邮箱按请求租户读取、不套数据权限。
     */
    public function sendMail(HttpRequest $request): Response
    {
        $req = MailTemplateSendReqVO::fromJson($request->jsonBody());
        $scope = WebSecurity::tenantScope($request);
        $operator = WebSecurity::operator($request);
        $userId = WebSecurity::loginUser($request)?->id;
        $id = $this->sender->sendSingleMailToAdmin($operator, $userId, $scope, $req->toMails, $req->ccMails, $req->bccMails, $req->templateCode, $req->templateParams);

        return Responses::success($id);
    }
}
