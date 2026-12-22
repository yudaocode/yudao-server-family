<?php

declare(strict_types=1);

namespace app\infra\datasource;

use app\framework\web\HttpRequest;
use app\framework\web\RequestVO;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use OpenApi\Attributes as OA;
use think\Response;

final class DataSourceConfigController
{
    public function __construct(private readonly DataSourceConfigService $service) {}

    #[RequestVO(DataSourceConfigSaveReqVO::class)]
    #[ResponseVO('int')]
    public function createDataSourceConfig(HttpRequest $request): Response
    {
        $req = DataSourceConfigSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);

        return Responses::success($this->service->createDataSourceConfig(WebSecurity::operator($request), $req));
    }

    #[RequestVO(DataSourceConfigSaveReqVO::class)]
    #[ResponseVO('bool')]
    public function updateDataSourceConfig(HttpRequest $request): Response
    {
        $req = DataSourceConfigSaveReqVO::fromJson($request->jsonBody());
        WebSecurity::authorize($request);
        $this->service->updateDataSourceConfig(WebSecurity::operator($request), $req);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO('bool')]
    public function deleteDataSourceConfig(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);
        $this->service->deleteDataSourceConfig(WebSecurity::operator($request), $id);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'ids', in: 'query', required: true, schema: new OA\Schema(type: 'array', items: new OA\Items(type: 'integer')))]
    #[ResponseVO('bool')]
    public function deleteDataSourceConfigList(HttpRequest $request): Response
    {
        $ids = $request->parameters()->requiredLongList('ids');
        WebSecurity::authorize($request);
        $this->service->deleteDataSourceConfigList(WebSecurity::operator($request), $ids->values);

        return Responses::success(true);
    }

    #[OA\Parameter(name: 'id', in: 'query', required: true, schema: new OA\Schema(type: 'integer'))]
    #[ResponseVO(DataSourceConfigDO::class)]
    public function getDataSourceConfig(HttpRequest $request): Response
    {
        $id = $request->parameters()->requiredLong('id');
        WebSecurity::authorize($request);

        return Responses::success($this->service->getDataSourceConfig($id)?->toRespVO());
    }

    #[ResponseVO(DataSourceConfigDO::class, list: true)]
    public function getDataSourceConfigList(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);

        return Responses::success(array_map(
            static fn(DataSourceConfigDO $config): array => $config->toRespVO(),
            $this->service->getDataSourceConfigList(),
        ));
    }
}
