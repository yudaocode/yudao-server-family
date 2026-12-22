<?php

declare(strict_types=1);

namespace app\system\notify;

use app\framework\common\enums\CommonStatus;
use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use OpenApi\Attributes as OA;
use think\Response;

final class NotifyTemplateController
{
    public function __construct(
        private readonly NotifyTemplateService $service,
        private readonly YudaoConfig $config,
    ) {}

    #[RequestVO(NotifyTemplateSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createNotifyTemplate(HttpRequest $request): Response
    {
        $req = NotifyTemplateSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createNotifyTemplate(WebSecurity::operator($request), $req));
    }

    #[RequestVO(NotifyTemplateSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateNotifyTemplate(HttpRequest $request): Response
    {
        $req = NotifyTemplateSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateNotifyTemplate(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteNotifyTemplate(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteNotifyTemplate(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteNotifyTemplateList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteNotifyTemplateList(WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(NotifyTemplateDO::class)]
    public function getNotifyTemplate(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getNotifyTemplate($id)?->toRespVO());
    }

    /**
     * NotifyTemplatePageReqVO（@Valid）：code、name、status、createTime 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'code', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(NotifyTemplateDO::class, page: true)]
    public function getNotifyTemplatePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $code = $binder->string('code');
        $name = $binder->string('name');
        $status = $binder->int('status');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getNotifyTemplatePage($page, $code, $name, $status, $createTime);

        return Responses::success(PageResult::of($total, $rows, static fn(NotifyTemplateDO $template): array => $template->toRespVO()));
    }

    #[ResponseVO(NotifyTemplateDO::class, 'toSimpleRespVO', list: true)]
    public function getSimpleNotifyTemplateList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);

        return Responses::success(array_map(
            static fn(NotifyTemplateDO $template): array => $template->toSimpleRespVO(),
            $this->service->getNotifyTemplateListByStatus(CommonStatus::ENABLE),
        ));
    }

    #[RequestVO(NotifyTemplateSendReqVO::class)]
    #[ResponseVO('int')]
    public function sendNotify(HttpRequest $request): Response
    {
        $req = NotifyTemplateSendReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->sendSingleNotify($tenant, WebSecurity::operator($request), $req));
    }
}
