<?php

declare(strict_types=1);

namespace app\system\post;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class PostController
{
    public function __construct(
        private readonly PostService $service,
        private readonly YudaoConfig $config,
    ) {}

    public function createPost(HttpRequest $request): Response
    {
        $req = PostSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->createPost($tenant, WebSecurity::operator($request), $req));
    }

    public function updatePost(HttpRequest $request): Response
    {
        $req = PostSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updatePost($tenant, WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    public function deletePost(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deletePost($tenant, WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    public function deletePostList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deletePostList($tenant, WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    public function getPost(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->getPost($tenant, $id)?->toRespVO());
    }

    public function getSimplePostList(HttpRequest $request): Response
    {
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success(array_map(static fn(PostDO $post): array => $post->toSimpleRespVO(), $this->service->getSimplePostList($tenant)));
    }

    /**
     * PostPageReqVO（@Validated）：code、name、status 与分页参数。
     */
    public function getPostPage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $code = $binder->string('code');
        $name = $binder->string('name');
        $status = $binder->int('status');
        $binder->check();
        $tenant = WebSecurity::tenantScope($request);
        [$total, $rows] = $this->service->getPostPage($tenant, $page, $code, $name, $status);

        return Responses::success(PageResult::of($total, $rows, static fn(PostDO $post): array => $post->toRespVO()));
    }
}
