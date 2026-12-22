<?php

declare(strict_types=1);

namespace app\system\post;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\dict\DictLookup;
use app\framework\excel\Cell;
use app\framework\excel\DictConvert;
use app\framework\excel\ExcelResponses;
use app\framework\excel\Sheet;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\PageParam;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\system\enums\DictTypes;
use OpenApi\Attributes as OA;
use think\Response;

final class PostController
{
    public function __construct(
        private readonly PostService $service,
        private readonly YudaoConfig $config,
        private readonly DictLookup $dicts,
    ) {}

    #[RequestVO(PostSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createPost(HttpRequest $request): Response
    {
        $req = PostSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->createPost($tenant, WebSecurity::operator($request), $req));
    }

    #[RequestVO(PostSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updatePost(HttpRequest $request): Response
    {
        $req = PostSaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->updatePost($tenant, WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deletePost(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deletePost($tenant, WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deletePostList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->deletePostList($tenant, WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(PostDO::class)]
    public function getPost(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->getPost($tenant, $id)?->toRespVO());
    }

    #[ResponseVO(PostDO::class, 'toSimpleRespVO', list: true)]
    public function getSimplePostList(HttpRequest $request): Response
    {
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success(array_map(static fn(PostDO $post): array => $post->toSimpleRespVO(), $this->service->getSimplePostList($tenant)));
    }

    /**
     * PostPageReqVO（@Validated）：code、name、status 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'code', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO(PostDO::class, page: true)]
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

    /**
     * PostController#export：岗位数据.xls，工作表「岗位列表」；PostPageReqVO（@Validated），pageSize 取 PAGE_SIZE_NONE 查全部。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'status', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'code', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function export(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $binder->page(true);
        $code = $binder->string('code');
        $name = $binder->string('name');
        $status = $binder->int('status');
        $binder->check();
        $tenant = WebSecurity::tenantScope($request);
        [, $rows] = $this->service->getPostPage($tenant, new PageParam(1, PageParam::PAGE_SIZE_NONE), $code, $name, $status);
        $sheet = new Sheet('岗位列表', ['岗位序号', '岗位名称', '岗位编码', '岗位排序', '状态']);
        foreach ($rows as $post) {
            $sheet->add(
                Cell::long($post->id),
                Cell::text($post->name),
                Cell::text($post->code),
                Cell::int($post->sort),
                DictConvert::cell($this->dicts, DictTypes::COMMON_STATUS, $post->status),
            );
        }

        return ExcelResponses::write('岗位数据.xls', $sheet);
    }
}
