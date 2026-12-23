"""管理后台 - 字典类型、字典数据，对应 Java DictTypeController、DictDataController。

字典表是 @TenantIgnore 的实体，但控制器没有 @TenantIgnore：接口照常要求租户与登录。
"""

from __future__ import annotations

from sqlalchemy import RowMapping
from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.enums import STATUS_VALUES
from app.framework.common.exception import invalid_param
from app.framework.common.pojo import PageResult
from app.framework.dict import Dicts
from app.framework.excel import Sheet, dict_cell, export_page, integer, long, text, write
from app.framework.security import AUTHENTICATED, PERMIT_ALL, require_permission
from app.framework.web.params import FORMAT_FIRST, QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json, request_param
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, operator
from app.system.dict.schemas import (
    AppDictDataRespVO,
    DictDataRespVO,
    DictDataSaveReqVO,
    DictDataSimpleRespVO,
    DictTypeRespVO,
    DictTypeSaveReqVO,
    DictTypeSimpleRespVO,
)
from app.system.dict.service import DictService
from app.system.enums import DICT_TYPE_COMMON_STATUS

CREATE = require_permission("system:dict:create")
UPDATE = require_permission("system:dict:update")
DELETE = require_permission("system:dict:delete")
QUERY = require_permission("system:dict:query")
EXPORT = require_permission("system:dict:export")


def register(routes: RouteGroup, service: DictService) -> None:
    _register_type(routes, service)
    _register_data(routes, service)


def register_app(routes: RouteGroup, service: DictService) -> None:
    @routes.route(
        "GET",
        "/system/dict-data/type",
        PERMIT_ALL,
        summary="根据字典类型查询字典数据信息",
        query={"type": str},
        result=list[AppDictDataRespVO],
    )
    async def get_dict_data_list_by_type(request: Request) -> Response:
        type_ = await request_param(request, "type")
        rows = await service.get_enabled_dict_data_list(type_)
        return success([AppDictDataRespVO.of(row) for row in rows])


def _register_type(routes: RouteGroup, service: DictService) -> None:
    @routes.route(
        "POST", "/system/dict-type/create", CREATE, summary="创建字典类型", body=DictTypeSaveReqVO, result=int
    )
    async def create_dict_type(request: Request) -> Response:
        req = await bind_json(request, DictTypeSaveReqVO)
        await authorize(request)
        return success(await service.create_dict_type(operator(request), req))

    @routes.route(
        "PUT", "/system/dict-type/update", UPDATE, summary="修改字典类型", body=DictTypeSaveReqVO, result=bool
    )
    async def update_dict_type(request: Request) -> Response:
        req = await bind_json(request, DictTypeSaveReqVO)
        await authorize(request)
        await service.update_dict_type(operator(request), req)
        return success(True)

    @routes.route("DELETE", "/system/dict-type/delete", DELETE, summary="删除字典类型", query={"id": int}, result=bool)
    async def delete_dict_type(request: Request) -> Response:
        type_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_dict_type(type_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/dict-type/delete-list",
        DELETE,
        summary="批量删除字典类型",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_dict_type_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await service.delete_dict_type_list(ids.values, ids.empty)
        return success(True)

    async def type_page(request: Request, export: bool) -> PageResult[RowMapping]:
        """@Valid DictTypePageReqVO，再判定权限；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        name, type_, status = binder.string("name"), binder.string("type"), binder.int32("status")
        create_time = binder.time_range("createTime", FORMAT_FIRST)
        binder.max_length(type_, 100, "字典类型类型长度不能超过100个字符")
        binder.check()
        await authorize(request)
        page = export_page(page) if export else page
        return await service.get_dict_type_page(page, name, type_, status, create_time)

    @routes.route(
        "GET",
        "/system/dict-type/page",
        QUERY,
        summary="获得字典类型的分页列表",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "name": str | None,
            "type": str | None,
            "status": int | None,
        },
        result=PageResult[DictTypeRespVO],
    )
    async def get_dict_type_page(request: Request) -> Response:
        result = await type_page(request, False)
        return success(result.map(DictTypeRespVO.of).to_wire())

    @routes.route(
        "GET",
        "/system/dict-type/export-excel",
        QUERY,
        summary="导出数据类型",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "name": str | None,
            "type": str | None,
            "status": int | None,
        },
    )
    async def export_dict_type(request: Request) -> Response:
        """DictTypeController#export：字典类型.xls，工作表「数据」。"""
        result = await type_page(request, True)
        dicts = Dicts(service)
        sheet = Sheet("数据", "字典主键", "字典名称", "字典类型", "状态")
        for row in result.items:
            sheet.add(
                long(row["id"]),
                text(row["name"]),
                text(row["type"]),
                await dict_cell(dicts, DICT_TYPE_COMMON_STATUS, row["status"]),
            )
        return await write("字典类型.xls", sheet)

    @routes.route(
        "GET", "/system/dict-type/get", QUERY, summary="查询字典类型详细", query={"id": int}, result=DictTypeRespVO
    )
    async def get_dict_type(request: Request) -> Response:
        type_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_dict_type(type_id)
        return success(DictTypeRespVO.of(row) if row is not None else None)

    async def simple_list(request: Request) -> Response:
        return success([DictTypeSimpleRespVO.of(row) for row in await service.get_dict_type_list()])

    @routes.route(
        "GET",
        "/system/dict-type/list-all-simple",
        AUTHENTICATED,
        summary="获得全部字典类型列表",
        result=list[DictTypeSimpleRespVO],
    )
    async def get_simple_dict_type_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "GET",
        "/system/dict-type/simple-list",
        AUTHENTICATED,
        summary="获得全部字典类型列表",
        result=list[DictTypeSimpleRespVO],
    )
    async def get_simple_dict_type_list(request: Request) -> Response:
        return await simple_list(request)


def _register_data(routes: RouteGroup, service: DictService) -> None:
    @routes.route(
        "POST", "/system/dict-data/create", CREATE, summary="新增字典数据", body=DictDataSaveReqVO, result=int
    )
    async def create_dict_data(request: Request) -> Response:
        req = await bind_json(request, DictDataSaveReqVO)
        await authorize(request)
        return success(await service.create_dict_data(operator(request), req))

    @routes.route(
        "PUT", "/system/dict-data/update", UPDATE, summary="修改字典数据", body=DictDataSaveReqVO, result=bool
    )
    async def update_dict_data(request: Request) -> Response:
        req = await bind_json(request, DictDataSaveReqVO)
        await authorize(request)
        await service.update_dict_data(operator(request), req)
        return success(True)

    @routes.route("DELETE", "/system/dict-data/delete", DELETE, summary="删除字典数据", query={"id": int}, result=bool)
    async def delete_dict_data(request: Request) -> Response:
        data_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_dict_data(operator(request), data_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/dict-data/delete-list",
        DELETE,
        summary="批量删除字典数据",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_dict_data_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await service.delete_dict_data_list(operator(request), ids.values)
        return success(True)

    async def simple_list(request: Request) -> Response:
        return success([DictDataSimpleRespVO.of(row) for row in await service.get_enabled_dict_data_list()])

    @routes.route(
        "GET",
        "/system/dict-data/list-all-simple",
        AUTHENTICATED,
        summary="获得全部字典数据列表",
        result=list[DictDataSimpleRespVO],
    )
    async def get_simple_dict_data_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "GET",
        "/system/dict-data/simple-list",
        AUTHENTICATED,
        summary="获得全部字典数据列表",
        result=list[DictDataSimpleRespVO],
    )
    async def get_simple_dict_data_list(request: Request) -> Response:
        return await simple_list(request)

    async def data_page(request: Request, export: bool) -> PageResult[RowMapping]:
        """@Valid DictDataPageReqVO，再判定权限；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        label, type_, status = binder.string("label"), binder.string("dictType"), binder.int32("status")
        binder.max_length(label, 100, "字典标签长度不能超过100个字符")
        binder.max_length(type_, 100, "字典类型类型长度不能超过100个字符")

        def check_status() -> None:
            if status is not None and status not in STATUS_VALUES:
                raise invalid_param("修改状态必须是 [0, 1]")

        binder.validate(check_status)
        binder.check()
        await authorize(request)
        return await service.get_dict_data_page(export_page(page) if export else page, label, type_, status)

    @routes.route(
        "GET",
        "/system/dict-data/page",
        QUERY,
        summary="获得字典类型的分页列表",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "label": str | None,
            "dictType": str | None,
            "status": int | None,
        },
        result=PageResult[DictDataRespVO],
    )
    async def get_dict_data_page(request: Request) -> Response:
        result = await data_page(request, False)
        return success(result.map(DictDataRespVO.of).to_wire())

    @routes.route(
        "GET",
        "/system/dict-data/export-excel",
        EXPORT,
        summary="导出字典数据",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "label": str | None,
            "dictType": str | None,
            "status": int | None,
        },
    )
    async def export_dict_data(request: Request) -> Response:
        """DictDataController#export：字典数据.xls，工作表「数据」。"""
        result = await data_page(request, True)
        dicts = Dicts(service)
        sheet = Sheet("数据", "字典编码", "字典排序", "字典标签", "字典键值", "字典类型", "状态")
        for row in result.items:
            sheet.add(
                long(row["id"]),
                integer(row["sort"]),
                text(row["label"]),
                text(row["value"]),
                text(row["dict_type"]),
                await dict_cell(dicts, DICT_TYPE_COMMON_STATUS, row["status"]),
            )
        return await write("字典数据.xls", sheet)

    @routes.route(
        "GET", "/system/dict-data/get", QUERY, summary="查询字典数据详细", query={"id": int}, result=DictDataRespVO
    )
    async def get_dict_data(request: Request) -> Response:
        data_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_dict_data(data_id)
        return success(DictDataRespVO.of(row) if row is not None else None)
