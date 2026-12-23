"""管理后台 - 参数配置，对应 Java ConfigController。ConfigDO 是 @TenantIgnore 实体，控制器没有 @TenantIgnore：
接口照常要求租户与登录。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageResult
from app.framework.dict import DictApi, Dicts
from app.framework.excel import Sheet, date_time, dict_cell, export_page, long, text, write
from app.framework.security import AUTHENTICATED, require_permission
from app.framework.web.params import QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json, request_param
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, operator
from app.infra.config.schemas import ConfigRespVO, ConfigSaveReqVO
from app.infra.config.service import ConfigService
from app.infra.enums import CONFIG_GET_VALUE_ERROR_IF_VISIBLE, DICT_TYPE_BOOLEAN_STRING, DICT_TYPE_CONFIG_TYPE


def register(routes: RouteGroup, service: ConfigService, dicts: DictApi) -> None:
    @routes.route(
        "POST",
        "/infra/config/create",
        require_permission("infra:config:create"),
        summary="创建参数配置",
        body=ConfigSaveReqVO,
        result=int,
    )
    async def create_config(request: Request) -> Response:
        req = await bind_json(request, ConfigSaveReqVO)
        await authorize(request)
        return success(await service.create_config(operator(request), req))

    @routes.route(
        "PUT",
        "/infra/config/update",
        require_permission("infra:config:update"),
        summary="修改参数配置",
        body=ConfigSaveReqVO,
        result=bool,
    )
    async def update_config(request: Request) -> Response:
        req = await bind_json(request, ConfigSaveReqVO)
        await authorize(request)
        await service.update_config(operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/infra/config/delete",
        require_permission("infra:config:delete"),
        summary="删除参数配置",
        query={"id": int},
        result=bool,
    )
    async def delete_config(request: Request) -> Response:
        config_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_config(operator(request), config_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/infra/config/delete-list",
        require_permission("infra:config:delete"),
        summary="批量删除参数配置",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_config_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await service.delete_config_list(operator(request), ids.values, ids.empty)
        return success(True)

    @routes.route(
        "GET",
        "/infra/config/get",
        require_permission("infra:config:query"),
        summary="获得参数配置",
        query={"id": int},
        result=ConfigRespVO,
    )
    async def get_config(request: Request) -> Response:
        config_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_config(config_id)
        return success(ConfigRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/infra/config/get-value-by-key",
        AUTHENTICATED,
        summary="根据参数键名查询参数值",
        query={"key": str},
        result=str,
    )
    async def get_config_value_by_key(request: Request) -> Response:
        """不存在时 data 为 null；不可见的配置报 1001000004。"""
        key = await request_param(request, "key")
        row = await service.get_config_by_key(key)
        if row is None:
            return success(None)
        if not row["visible"]:
            raise ServiceException.of(CONFIG_GET_VALUE_ERROR_IF_VISIBLE)
        return success(row["value"])

    async def config_page(request: Request, export: bool) -> PageResult[ConfigRespVO]:
        """分页带 @Valid，导出不带（不校验分页参数）；绑定后再判定权限，导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page(validate=not export)
        name, key, type_ = binder.string("name"), binder.string("key"), binder.int32("type")
        create_time = binder.time_range("createTime")
        binder.check()
        await authorize(request)
        result = await service.get_config_page(export_page(page) if export else page, name, key, type_, create_time)
        return result.map(ConfigRespVO.of)

    @routes.route(
        "GET",
        "/infra/config/page",
        require_permission("infra:config:query"),
        summary="获取参数配置分页",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "name": str | None,
            "key": str | None,
            "type": int | None,
        },
        result=PageResult[ConfigRespVO],
    )
    async def get_config_page(request: Request) -> Response:
        return success((await config_page(request, False)).to_wire())

    @routes.route(
        "GET",
        "/infra/config/export-excel",
        require_permission("infra:config:export"),
        summary="导出参数配置",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "name": str | None,
            "key": str | None,
            "type": int | None,
        },
    )
    async def export_config(request: Request) -> Response:
        """ConfigController#exportConfig（参数没有 @Valid）：参数配置.xls，工作表「数据」。"""
        result = await config_page(request, True)
        lookup = Dicts(dicts)
        sheet = Sheet(
            "数据",
            "参数配置序号",
            "参数分类",
            "参数名称",
            "参数键名",
            "参数键值",
            "参数类型",
            "是否可见",
            "备注",
            "创建时间",
        )
        for row in result.items:
            sheet.add(
                long(row.id),
                text(row.category),
                text(row.name),
                text(row.key),
                text(row.value),
                await dict_cell(lookup, DICT_TYPE_CONFIG_TYPE, row.type),
                await dict_cell(lookup, DICT_TYPE_BOOLEAN_STRING, row.visible),
                text(row.remark),
                date_time(row.create_time),
            )
        return await write("参数配置.xls", sheet)
