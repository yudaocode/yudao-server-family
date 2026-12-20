"""管理后台 - 参数配置，对应 Java ConfigController。ConfigDO 是 @TenantIgnore 实体，控制器没有 @TenantIgnore：
接口照常要求租户与登录。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.exception import ServiceException
from app.framework.security import AUTHENTICATED, require_permission
from app.framework.web.params import QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json, request_param
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, operator
from app.infra.config.schemas import ConfigRespVO, ConfigSaveReqVO
from app.infra.config.service import ConfigService
from app.infra.error_code import CONFIG_GET_VALUE_ERROR_IF_VISIBLE


def register(routes: RouteGroup, service: ConfigService) -> None:
    @routes.route("POST", "/infra/config/create", require_permission("infra:config:create"), summary="创建参数配置")
    async def create_config(request: Request) -> Response:
        req = await bind_json(request, ConfigSaveReqVO)
        await authorize(request)
        return success(await service.create_config(operator(request), req))

    @routes.route("PUT", "/infra/config/update", require_permission("infra:config:update"), summary="修改参数配置")
    async def update_config(request: Request) -> Response:
        req = await bind_json(request, ConfigSaveReqVO)
        await authorize(request)
        await service.update_config(operator(request), req)
        return success(True)

    @routes.route("DELETE", "/infra/config/delete", require_permission("infra:config:delete"), summary="删除参数配置")
    async def delete_config(request: Request) -> Response:
        config_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_config(operator(request), config_id)
        return success(True)

    @routes.route(
        "DELETE", "/infra/config/delete-list", require_permission("infra:config:delete"), summary="批量删除参数配置"
    )
    async def delete_config_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await service.delete_config_list(operator(request), ids.values, ids.empty)
        return success(True)

    @routes.route("GET", "/infra/config/get", require_permission("infra:config:query"), summary="获得参数配置")
    async def get_config(request: Request) -> Response:
        config_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_config(config_id)
        return success(ConfigRespVO.of(row) if row is not None else None)

    @routes.route("GET", "/infra/config/get-value-by-key", AUTHENTICATED, summary="根据参数键名查询参数值")
    async def get_config_value_by_key(request: Request) -> Response:
        """不存在时 data 为 null；不可见的配置报 1001000004。"""
        key = await request_param(request, "key")
        row = await service.get_config_by_key(key)
        if row is None:
            return success(None)
        if not row["visible"]:
            raise ServiceException.of(CONFIG_GET_VALUE_ERROR_IF_VISIBLE)
        return success(row["value"])

    @routes.route("GET", "/infra/config/page", require_permission("infra:config:query"), summary="获取参数配置分页")
    async def get_config_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        name, key, type_ = binder.string("name"), binder.string("key"), binder.int32("type")
        create_time = binder.time_range("createTime")
        binder.check()
        await authorize(request)
        result = await service.get_config_page(page, name, key, type_, create_time)
        return success(result.map(ConfigRespVO.of).to_wire())
