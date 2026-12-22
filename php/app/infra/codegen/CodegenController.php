<?php

declare(strict_types=1);

namespace app\infra\codegen;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use app\infra\codegen\meta\DbTableInfo;
use app\infra\file\FileTypeUtils;
use OpenApi\Attributes as OA;
use think\Response;

final class CodegenController
{
    public function __construct(
        private readonly CodegenService $service,
        private readonly YudaoConfig $config,
    ) {}

    #[OA\Parameter(name: 'dataSourceConfigId', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'name', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'comment', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO('list<array{name: string, comment: string|null}>')]
    public function getDatabaseTableList(HttpRequest $request): Response
    {
        $params = $request->parameters();
        $dataSourceConfigId = $params->requiredLong('dataSourceConfigId');
        WebSecurity::authorize($request);
        $tables = $this->service->getDatabaseTableList($dataSourceConfigId, $params->optionalString('name'), $params->optionalString('comment'));

        return Responses::success(array_map(
            static fn(DbTableInfo $table): array => ['name' => $table->name, 'comment' => $table->comment],
            $tables,
        ));
    }

    #[OA\Parameter(name: 'dataSourceConfigId', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(CodegenTableDO::class, list: true)]
    public function getCodegenTableList(HttpRequest $request): Response
    {
        $dataSourceConfigId = $request->parameters()->requiredLong('dataSourceConfigId');
        WebSecurity::authorize($request);

        return Responses::success(array_map(
            static fn(CodegenTableDO $table): array => $table->toRespVO(),
            $this->service->getCodegenTableList($dataSourceConfigId),
        ));
    }

    /**
     * CodegenTablePageReqVO（@Valid）：tableName、tableComment、className、createTime 与分页参数。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'tableName', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'tableComment', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'className', in: 'query', required: false, schema: new OA\Schema(type: 'string'))]
    #[OA\Parameter(name: 'createTime', in: 'query', required: false, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'string')))]
    #[ResponseVO(CodegenTableDO::class, page: true)]
    public function getCodegenTablePage(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(true);
        $tableName = $binder->string('tableName');
        $tableComment = $binder->string('tableComment');
        $className = $binder->string('className');
        $createTime = $binder->timeRange('createTime');
        $binder->check();
        WebSecurity::authorize($request);
        [$total, $rows] = $this->service->getCodegenTablePage($page, $tableName, $tableComment, $className, $createTime);

        return Responses::success(PageResult::of($total, $rows, static fn(CodegenTableDO $table): array => $table->toRespVO()));
    }

    /**
     * 表不存在时 table 为 null、columns 为空数组（BeanUtils.toBean(null) 为 null），不报错。
     */
    #[OA\Parameter(name: 'tableId', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('array{table: ' . CodegenTableDO::class . '|null, columns: list<' . CodegenColumnDO::class . '>}')]
    public function getCodegenDetail(HttpRequest $request): Response
    {
        $tableId = $request->parameters()->requiredLong('tableId');
        WebSecurity::authorize($request);
        $table = $this->service->getCodegenTable($tableId);

        return Responses::success([
            'table' => $table?->toRespVO(),
            'columns' => array_map(
                static fn(CodegenColumnDO $column): array => $column->toRespVO(),
                $this->service->getCodegenColumnList($tableId),
            ),
        ]);
    }

    /**
     * 作者取登录用户的昵称（SecurityFrameworkUtils#getLoginUserNickname，访问令牌里的 nickname，没有时为 null）。
     */
    #[RequestVO(CodegenCreateListReqVO::class, required: ['tableNames'])]
    #[ResponseVO('list<int>')]
    public function createCodegenList(HttpRequest $request): Response
    {
        $req = CodegenCreateListReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $author = WebSecurity::loginUser($request)?->info['nickname'] ?? null;

        return Responses::success($this->service->createCodegenList(WebSecurity::operator($request), $author, $req));
    }

    #[RequestVO(CodegenUpdateReqVO::class, required: ['columns'])]
    #[ResponseVO('bool')]
    public function updateCodegen(HttpRequest $request): Response
    {
        $req = CodegenUpdateReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateCodegen(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'tableId', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function syncCodegenFromDB(HttpRequest $request): Response
    {
        $tableId = $request->parameters()->requiredLong('tableId');
        WebSecurity::authorize($request);
        $this->service->syncCodegenFromDB(WebSecurity::operator($request), $tableId);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'tableId', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteCodegen(HttpRequest $request): Response
    {
        $tableId = $request->parameters()->requiredLong('tableId');
        WebSecurity::authorize($request);
        $this->service->deleteCodegen(WebSecurity::operator($request), $tableId);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'tableIds', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteCodegenList(HttpRequest $request): Response
    {
        $tableIds = $request->parameters()->requiredLongList('tableIds');
        WebSecurity::authorize($request);
        $this->service->deleteCodegenList(WebSecurity::operator($request), $tableIds);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'tableId', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('list<array{filePath: string, code: string}>')]
    public function previewCodegen(HttpRequest $request): Response
    {
        $tableId = $request->parameters()->requiredLong('tableId');
        WebSecurity::authorize($request);

        return Responses::success(array_map(
            static fn(array $file): array => ['filePath' => $file[0], 'code' => $file[1]],
            $this->service->generationCodes($tableId),
        ));
    }

    /**
     * CodegenController#downloadCodegen：hutool ZipUtil.zip 按生成顺序写入各文件（DEFLATED，不写目录项），经
     * FileTypeUtils#writeAttachment 以附件输出 codegen.zip（application/zip 不是图片，按 attachment）。
     */
    #[OA\Parameter(name: 'tableId', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(mediaType: 'application/zip')]
    public function downloadCodegen(HttpRequest $request): Response
    {
        $tableId = $request->parameters()->requiredLong('tableId');
        WebSecurity::authorize($request);
        $content = ZipWriter::zip($this->service->generationCodes($tableId), $this->config->now());

        return FileTypeUtils::attachment('codegen.zip', $content);
    }
}
