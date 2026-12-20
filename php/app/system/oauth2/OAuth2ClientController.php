<?php

declare(strict_types=1);

namespace app\system\oauth2;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class OAuth2ClientController
{
    public function __construct(
        private readonly OAuth2ClientService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function createOAuth2Client(HttpRequest $request): Response
    {
        $req = OAuth2ClientSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createOAuth2Client(WebSecurity::operator($request), $req));
    }

    public function updateOAuth2Client(HttpRequest $request): Response
    {
        $req = OAuth2ClientSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateOAuth2Client(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    public function deleteOAuth2Client(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteOAuth2Client(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    public function deleteOAuth2ClientList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteOAuth2ClientList(WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    public function getOAuth2Client(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getOAuth2Client($id)?->toRespVO());
    }

    /**
     * OAuth2ClientPageReqVO（@Valid）：name、status 与分页参数。
     */
    public function getOAuth2ClientPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $name = $binder->string('name');
        $status = $binder->int('status');
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getOAuth2ClientPage($page, $name, $status);

        return Responses::success(PageResult::of($total, $rows, static fn(OAuth2ClientDO $client): array => $client->toRespVO()));
    }
}
