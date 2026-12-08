<?php

declare(strict_types=1);

namespace app\infra\datasource;

use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class DataSourceConfigController
{
    public function __construct(private readonly DataSourceConfigService $service) {}

    public function createDataSourceConfig(HttpRequest $request): Response
    {
        $req = DataSourceConfigSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createDataSourceConfig(WebSecurity::operator($request), $req));
    }

    public function updateDataSourceConfig(HttpRequest $request): Response
    {
        $req = DataSourceConfigSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateDataSourceConfig(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    public function deleteDataSourceConfig(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteDataSourceConfig(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    public function deleteDataSourceConfigList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteDataSourceConfigList(WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    public function getDataSourceConfig(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getDataSourceConfig($id)?->toRespVO());
    }

    public function getDataSourceConfigList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);

        return Responses::success(array_map(
            static fn(DataSourceConfigDO $config): array => $config->toRespVO(),
            $this->service->getDataSourceConfigList(),
        ));
    }
}
