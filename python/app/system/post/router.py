"""管理后台 - 岗位，对应 Java PostController。"""

from __future__ import annotations

from sqlalchemy import RowMapping
from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.pojo import PageResult
from app.framework.dict import DictApi, Dicts
from app.framework.excel import Sheet, dict_cell, export_page, integer, long, text, write
from app.framework.security import AUTHENTICATED, require_permission
from app.framework.web.params import QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import operator, tenant_scope
from app.system.enums import DICT_TYPE_COMMON_STATUS
from app.system.post.schemas import PostRespVO, PostSaveReqVO, PostSimpleRespVO
from app.system.post.service import PostService


def register(routes: RouteGroup, service: PostService, dicts: DictApi) -> None:
    @routes.route(
        "POST",
        "/system/post/create",
        require_permission("system:post:create"),
        summary="创建岗位",
        body=PostSaveReqVO,
        result=int,
    )
    async def create_post(request: Request) -> Response:
        req = await bind_json(request, PostSaveReqVO)
        scope = await tenant_scope(request)
        return success(await service.create_post(scope, operator(request), req))

    @routes.route(
        "PUT",
        "/system/post/update",
        require_permission("system:post:update"),
        summary="修改岗位",
        body=PostSaveReqVO,
        result=bool,
    )
    async def update_post(request: Request) -> Response:
        req = await bind_json(request, PostSaveReqVO)
        scope = await tenant_scope(request)
        await service.update_post(scope, operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/post/delete",
        require_permission("system:post:delete"),
        summary="删除岗位",
        query={"id": int},
        result=bool,
    )
    async def delete_post(request: Request) -> Response:
        post_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        await service.delete_post(scope, operator(request), post_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/post/delete-list",
        require_permission("system:post:delete"),
        summary="批量删除岗位",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_post_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        scope = await tenant_scope(request)
        await service.delete_post_list(scope, operator(request), ids.values)
        return success(True)

    @routes.route(
        "GET",
        "/system/post/get",
        require_permission("system:post:query"),
        summary="获得岗位信息",
        query={"id": int},
        result=PostRespVO,
    )
    async def get_post(request: Request) -> Response:
        post_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_post(scope, post_id)
        return success(PostRespVO.of(row) if row is not None else None)

    async def simple_list(request: Request) -> Response:
        scope = await tenant_scope(request)
        return success([PostSimpleRespVO.of(row) for row in await service.get_simple_post_list(scope)])

    @routes.route(
        "GET", "/system/post/list-all-simple", AUTHENTICATED, summary="获取岗位全列表", result=list[PostSimpleRespVO]
    )
    async def get_simple_post_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "GET", "/system/post/simple-list", AUTHENTICATED, summary="获取岗位全列表", result=list[PostSimpleRespVO]
    )
    async def get_simple_post_list(request: Request) -> Response:
        return await simple_list(request)

    async def post_page(request: Request, export: bool) -> PageResult[RowMapping]:
        """@Validated PostPageReqVO，再判定权限；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        code, name, status = binder.string("code"), binder.string("name"), binder.int32("status")
        binder.check()
        scope = await tenant_scope(request)
        return await service.get_post_page(scope, export_page(page) if export else page, code, name, status)

    @routes.route(
        "GET",
        "/system/post/page",
        require_permission("system:post:query"),
        summary="获得岗位分页列表",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "code": str | None,
            "name": str | None,
            "status": int | None,
        },
        result=PageResult[PostRespVO],
    )
    async def get_post_page(request: Request) -> Response:
        result = await post_page(request, False)
        return success(result.map(PostRespVO.of).to_wire())

    @routes.route(
        "GET",
        "/system/post/export-excel",
        require_permission("system:post:export"),
        summary="岗位管理",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "code": str | None,
            "name": str | None,
            "status": int | None,
        },
    )
    async def export_post(request: Request) -> Response:
        """PostController#export：岗位数据.xls，工作表「岗位列表」。"""
        result = await post_page(request, True)
        lookup = Dicts(dicts)
        sheet = Sheet("岗位列表", "岗位序号", "岗位名称", "岗位编码", "岗位排序", "状态")
        for row in result.items:
            sheet.add(
                long(row["id"]),
                text(row["name"]),
                text(row["code"]),
                integer(row["sort"]),
                await dict_cell(lookup, DICT_TYPE_COMMON_STATUS, row["status"]),
            )
        return await write("岗位数据.xls", sheet)
