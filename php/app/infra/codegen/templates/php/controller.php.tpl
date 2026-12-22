<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

<?php if (!$ctx->isTree()): ?>
use app\framework\common\pojo\PageResult;
<?php endif ?>
use app\framework\config\YudaoConfig;
<?php if ($ctx->php->excelHasDict): ?>
use app\framework\dict\DictLookup;
<?php endif ?>
<?php if ($ctx->php->excelHasPlain): ?>
use app\framework\excel\Cell;
<?php endif ?>
<?php if ($ctx->php->excelHasDict): ?>
use app\framework\excel\DictConvert;
<?php endif ?>
use app\framework\excel\ExcelResponses;
use app\framework\excel\Sheet;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use OpenApi\Attributes as OA;
use think\Response;

final class <?= $ctx->php->name ?>Controller
{
    public function __construct(
        private readonly <?= $ctx->php->name ?>Service $service,
        private readonly YudaoConfig $config,
<?php if ($ctx->php->excelHasDict): ?>
        private readonly DictLookup $dicts,
<?php endif ?>
    ) {}

    <?= $ctx->php->requestVO() . "\n" ?>
    #[ResponseVO('int')]
    public function create<?= $ctx->php->name ?>(HttpRequest $request): Response
    {
        $req = <?= $ctx->php->name ?>SaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->create<?= $ctx->php->name ?>($tenant, WebSecurity::operator($request), $req));
    }

    <?= $ctx->php->requestVO() . "\n" ?>
    #[ResponseVO('bool')]
    public function update<?= $ctx->php->name ?>(HttpRequest $request): Response
    {
        $req = <?= $ctx->php->name ?>SaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->update<?= $ctx->php->name ?>($tenant, WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function delete<?= $ctx->php->name ?>(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->delete<?= $ctx->php->name ?>($tenant, WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

<?php if (!$ctx->isTree()): ?>
    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function delete<?= $ctx->php->name ?>List(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->delete<?= $ctx->php->name ?>List($tenant, WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

<?php endif ?>
    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(<?= $ctx->php->name ?>DO::class)]
    public function get<?= $ctx->php->name ?>(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->get<?= $ctx->php->name ?>($tenant, $id)?->toRespVO());
    }

<?php if (!$ctx->isTree()): ?>
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
<?php endif ?>
<?php foreach ($ctx->php->pageColumns as $c): ?>
    <?= $c->php->queryParameter() . "\n" ?>
<?php endforeach ?>
<?php if ($ctx->isTree()): ?>
    #[ResponseVO(<?= $ctx->php->name ?>DO::class, list: true)]
    public function get<?= $ctx->php->name ?>List(HttpRequest $request): Response
    {
        $req = <?= $ctx->php->name ?>ListReqVO::fromQuery(QueryBinder::of($request, $this->config->zone()));
        $rows = $this->service->get<?= $ctx->php->name ?>List(WebSecurity::tenantScope($request), $req);

        return Responses::success(array_map(static fn(<?= $ctx->php->name ?>DO $row): array => $row->toRespVO(), $rows));
    }
<?php else: ?>
    #[ResponseVO(<?= $ctx->php->name ?>DO::class, page: true)]
    public function get<?= $ctx->php->name ?>Page(HttpRequest $request): Response
    {
        $req = <?= $ctx->php->name ?>PageReqVO::fromQuery(QueryBinder::of($request, $this->config->zone()));
        $tenant = WebSecurity::tenantScope($request);
        [$total, $rows] = $this->service->get<?= $ctx->php->name ?>Page($tenant, $req);

        return Responses::success(PageResult::of($total, $rows, static fn(<?= $ctx->php->name ?>DO $row): array => $row->toRespVO()));
    }
<?php endif ?>

<?php foreach ($ctx->php->pageColumns as $c): ?>
    <?= $c->php->queryParameter() . "\n" ?>
<?php endforeach ?>
    #[ResponseVO(mediaType: 'application/vnd.ms-excel')]
    public function export<?= $ctx->php->name ?>Excel(HttpRequest $request): Response
    {
<?php if ($ctx->isTree()): ?>
        $req = <?= $ctx->php->name ?>ListReqVO::fromQuery(QueryBinder::of($request, $this->config->zone()));
        $rows = $this->service->get<?= $ctx->php->name ?>List(WebSecurity::tenantScope($request), $req);
<?php else: ?>
        $req = <?= $ctx->php->name ?>PageReqVO::fromQuery(QueryBinder::of($request, $this->config->zone()), export: true);
        [, $rows] = $this->service->get<?= $ctx->php->name ?>Page(WebSecurity::tenantScope($request), $req);
<?php endif ?>
        $sheet = new Sheet('数据', [<?= implode(', ', $ctx->php->excelHeaders) ?>]);
        foreach ($rows as $row) {
<?php if ($ctx->php->excelCells): ?>
            $sheet->add(
<?php foreach ($ctx->php->excelCells as $cell): ?>
                <?= $cell ?>,
<?php endforeach ?>
            );
<?php else: ?>
            $sheet->add();
<?php endif ?>
        }

        return ExcelResponses::write(<?= $ctx->php->excelFile ?>, $sheet);
    }
<?php foreach ($ctx->subs as $s): ?>

    // ==================== 子表（<?= $s->php->classComment ?>） ====================
<?php if ($ctx->isErp()): ?>

    /**
     * 分页参数不做校验（Java 的 PageParam 参数没有 @Valid），关联字段必填。
     */
    #[OA\Parameter(name: 'pageNo', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    #[OA\Parameter(name: 'pageSize', in: 'query', required: false, schema: new OA\Schema(type: 'integer'))]
    <?= $s->php->joinParameter() . "\n" ?>
    #[ResponseVO(<?= $s->php->name ?>DO::class, page: true)]
    public function get<?= $s->php->name ?>Page(HttpRequest $request): Response
    {
        $binder = QueryBinder::of($request, $this->config->zone());
        $page = $binder->page(false);
        $binder->check();
        $joinValue = $request->parameters()-><?= $s->php->joinParam ?>(<?= $s->php->joinKeyLiteral ?>);
        $tenant = WebSecurity::tenantScope($request);
        [$total, $rows] = $this->service->get<?= $s->php->name ?>Page($tenant, $page, $joinValue);

        return Responses::success(PageResult::of($total, $rows, static fn(<?= $s->php->name ?>DO $row): array => $row->toRespVO()));
    }

    #[RequestVO(<?= $s->php->name ?>SaveReqVO::class)]
    #[ResponseVO('int')]
    public function create<?= $s->php->name ?>(HttpRequest $request): Response
    {
        $req = <?= $s->php->name ?>SaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->create<?= $s->php->name ?>($tenant, WebSecurity::operator($request), $req));
    }

    #[RequestVO(<?= $s->php->name ?>SaveReqVO::class)]
    #[ResponseVO('bool')]
    public function update<?= $s->php->name ?>(HttpRequest $request): Response
    {
        $req = <?= $s->php->name ?>SaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->update<?= $s->php->name ?>($tenant, WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function delete<?= $s->php->name ?>(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->delete<?= $s->php->name ?>($tenant, WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function delete<?= $s->php->name ?>List(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->delete<?= $s->php->name ?>List($tenant, WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(<?= $s->php->name ?>DO::class)]
    public function get<?= $s->php->name ?>(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->get<?= $s->php->name ?>($tenant, $id)?->toRespVO());
    }
<?php elseif ($s->many): ?>

    <?= $s->php->joinParameter() . "\n" ?>
    #[ResponseVO(<?= $s->php->name ?>DO::class, list: true)]
    public function get<?= $s->php->name ?>ListBy<?= $s->joinName ?>(HttpRequest $request): Response
    {
        $joinValue = $request->parameters()-><?= $s->php->joinParam ?>(<?= $s->php->joinKeyLiteral ?>);
        $tenant = WebSecurity::tenantScope($request);
        $rows = $this->service->get<?= $s->php->name ?>ListBy<?= $s->joinName ?>($tenant, $joinValue);

        return Responses::success(array_map(static fn(<?= $s->php->name ?>DO $row): array => $row->toRespVO(), $rows));
    }
<?php else: ?>

    <?= $s->php->joinParameter() . "\n" ?>
    #[ResponseVO(<?= $s->php->name ?>DO::class)]
    public function get<?= $s->php->name ?>By<?= $s->joinName ?>(HttpRequest $request): Response
    {
        $joinValue = $request->parameters()-><?= $s->php->joinParam ?>(<?= $s->php->joinKeyLiteral ?>);
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->get<?= $s->php->name ?>By<?= $s->joinName ?>($tenant, $joinValue)?->toRespVO());
    }
<?php endif ?>
<?php endforeach ?>
}
