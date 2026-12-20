<?= "<?php\n" ?>

declare(strict_types=1);

namespace <?= $ctx->php->namespace ?>;

use app\framework\common\pojo\PageResult;
use app\framework\config\YudaoConfig;
use app\framework\web\binding\QueryBinder;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class <?= $ctx->php->name ?>Controller
{
    public function __construct(
        private readonly <?= $ctx->php->name ?>Service $service,
        private readonly YudaoConfig $config,
    ) {}

    public function create<?= $ctx->php->name ?>(HttpRequest $request): Response
    {
        $req = <?= $ctx->php->name ?>SaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->create<?= $ctx->php->name ?>($tenant, WebSecurity::operator($request), $req));
    }

    public function update<?= $ctx->php->name ?>(HttpRequest $request): Response
    {
        $req = <?= $ctx->php->name ?>SaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->update<?= $ctx->php->name ?>($tenant, WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    public function delete<?= $ctx->php->name ?>(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->delete<?= $ctx->php->name ?>($tenant, WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    public function delete<?= $ctx->php->name ?>List(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->delete<?= $ctx->php->name ?>List($tenant, WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    public function get<?= $ctx->php->name ?>(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->get<?= $ctx->php->name ?>($tenant, $id)?->toRespVO());
    }

    public function get<?= $ctx->php->name ?>Page(HttpRequest $request): Response
    {
        $req = <?= $ctx->php->name ?>PageReqVO::fromQuery(QueryBinder::of($request, $this->config->zone()));
        $tenant = WebSecurity::tenantScope($request);
        [$total, $rows] = $this->service->get<?= $ctx->php->name ?>Page($tenant, $req);

        return Responses::success(PageResult::of($total, $rows, static fn(<?= $ctx->php->name ?>DO $row): array => $row->toRespVO()));
    }
<?php foreach ($ctx->subs as $s): ?>

    // ==================== 子表（<?= $s->php->classComment ?>） ====================
<?php if ($ctx->isErp()): ?>

    /**
     * 分页参数不做校验（Java 的 PageParam 参数没有 @Valid），关联字段必填。
     */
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

    public function create<?= $s->php->name ?>(HttpRequest $request): Response
    {
        $req = <?= $s->php->name ?>SaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->create<?= $s->php->name ?>($tenant, WebSecurity::operator($request), $req));
    }

    public function update<?= $s->php->name ?>(HttpRequest $request): Response
    {
        $req = <?= $s->php->name ?>SaveReqVO::fromJson($request->jsonBody());
        $tenant = WebSecurity::tenantScope($request);
        $this->service->update<?= $s->php->name ?>($tenant, WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    public function delete<?= $s->php->name ?>(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->delete<?= $s->php->name ?>($tenant, WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    public function delete<?= $s->php->name ?>List(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        $tenant = WebSecurity::tenantScope($request);
        $this->service->delete<?= $s->php->name ?>List($tenant, WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    public function get<?= $s->php->name ?>(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->get<?= $s->php->name ?>($tenant, $id)?->toRespVO());
    }
<?php elseif ($s->many): ?>

    public function get<?= $s->php->name ?>ListBy<?= $s->joinName ?>(HttpRequest $request): Response
    {
        $joinValue = $request->parameters()-><?= $s->php->joinParam ?>(<?= $s->php->joinKeyLiteral ?>);
        $tenant = WebSecurity::tenantScope($request);
        $rows = $this->service->get<?= $s->php->name ?>ListBy<?= $s->joinName ?>($tenant, $joinValue);

        return Responses::success(array_map(static fn(<?= $s->php->name ?>DO $row): array => $row->toRespVO(), $rows));
    }
<?php else: ?>

    public function get<?= $s->php->name ?>By<?= $s->joinName ?>(HttpRequest $request): Response
    {
        $joinValue = $request->parameters()-><?= $s->php->joinParam ?>(<?= $s->php->joinKeyLiteral ?>);
        $tenant = WebSecurity::tenantScope($request);

        return Responses::success($this->service->get<?= $s->php->name ?>By<?= $s->joinName ?>($tenant, $joinValue)?->toRespVO());
    }
<?php endif ?>
<?php endforeach ?>
}
