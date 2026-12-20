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
}
