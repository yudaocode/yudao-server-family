<?php

declare(strict_types=1);

namespace app\system\mail;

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

final class MailAccountController
{
    public function __construct(
        private readonly MailAccountService $service,
        private readonly YudaoConfig $config,
    ) {}

    #[RequestVO(MailAccountSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createMailAccount(HttpRequest $request): Response
    {
        $req = MailAccountSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createMailAccount(WebSecurity::operator($request), $req));
    }

    #[RequestVO(MailAccountSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateMailAccount(HttpRequest $request): Response
    {
        $req = MailAccountSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateMailAccount(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteMailAccount(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteMailAccount(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteMailAccountList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteMailAccountList(WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(MailAccountDO::class)]
    public function getMailAccount(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getMailAccount($id)?->toRespVO());
    }

    /**
     * MailAccountPageReqVO（@Valid）：mail、username 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'mail', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'username', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO(MailAccountDO::class, page: true)]
    public function getMailAccountPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $filter = ['mail' => $binder->string('mail'), 'username' => $binder->string('username')];
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getMailAccountPage($page, $filter);

        return Responses::success(PageResult::of($total, $rows, static fn(MailAccountDO $account): array => $account->toRespVO()));
    }

    /**
     * 全部账号，按编号升序，只要求登录。
     */
    #[ResponseVO(MailAccountDO::class, 'toSimpleRespVO', list: true)]
    public function getSimpleMailAccountList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);

        return Responses::success(array_map(
            static fn(MailAccountDO $account): array => $account->toSimpleRespVO(),
            $this->service->getMailAccountList(),
        ));
    }
}
