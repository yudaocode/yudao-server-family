"""管理后台 - 数据源配置，对应 Java DataSourceConfigController（规则同 Go 参照 `internal/infra/db`）。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.security import require_permission
from app.framework.web.params import required_long, required_long_list
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, operator
from app.infra.datasource.schemas import DataSourceConfigRespVO, DataSourceConfigSaveReqVO
from app.infra.datasource.service import DataSourceConfig, DataSourceConfigService

_PREFIX = "/infra/data-source-config"


def _resp(config: DataSourceConfig) -> DataSourceConfigRespVO:
    return DataSourceConfigRespVO(
        id=config.id, name=config.name, url=config.url, username=config.username, create_time=config.create_time
    )


def register(routes: RouteGroup, service: DataSourceConfigService) -> None:
    @routes.route(
        "POST",
        _PREFIX + "/create",
        require_permission("infra:data-source-config:create"),
        summary="创建数据源配置",
        body=DataSourceConfigSaveReqVO,
        result=int,
    )
    async def create_data_source_config(request: Request) -> Response:
        req = await bind_json(request, DataSourceConfigSaveReqVO)
        await authorize(request)
        return success(await service.create_data_source_config(operator(request), req))

    @routes.route(
        "PUT",
        _PREFIX + "/update",
        require_permission("infra:data-source-config:update"),
        summary="更新数据源配置",
        body=DataSourceConfigSaveReqVO,
        result=bool,
    )
    async def update_data_source_config(request: Request) -> Response:
        req = await bind_json(request, DataSourceConfigSaveReqVO)
        await authorize(request)
        await service.update_data_source_config(operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        _PREFIX + "/delete",
        require_permission("infra:data-source-config:delete"),
        summary="删除数据源配置",
        query={"id": int},
        result=bool,
    )
    async def delete_data_source_config(request: Request) -> Response:
        config_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_data_source_config(operator(request), config_id)
        return success(True)

    @routes.route(
        "DELETE",
        _PREFIX + "/delete-list",
        require_permission("infra:data-source-config:delete"),
        summary="批量删除数据源配置",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_data_source_config_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await service.delete_data_source_config_list(operator(request), ids.values)
        return success(True)

    @routes.route(
        "GET",
        _PREFIX + "/get",
        require_permission("infra:data-source-config:query"),
        summary="获得数据源配置",
        query={"id": int},
        result=DataSourceConfigRespVO,
    )
    async def get_data_source_config(request: Request) -> Response:
        config_id = required_long(await Params.of(request), "id")
        await authorize(request)
        config = await service.get_data_source_config(config_id)
        return success(None if config is None else _resp(config))

    @routes.route(
        "GET",
        _PREFIX + "/list",
        require_permission("infra:data-source-config:query"),
        summary="获得数据源配置列表",
        result=list[DataSourceConfigRespVO],
    )
    async def get_data_source_config_list(request: Request) -> Response:
        await authorize(request)
        return success([_resp(config) for config in await service.get_data_source_config_list()])
