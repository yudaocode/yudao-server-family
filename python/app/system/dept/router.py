"""管理后台 - 部门，对应 Java DeptController。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.enums import STATUS_ENABLE
from app.framework.security import AUTHENTICATED, require_permission
from app.framework.web.params import QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import data_scope, operator, tenant_scope
from app.system.dept.schemas import DeptRespVO, DeptSaveReqVO, DeptSimpleRespVO
from app.system.dept.service import DeptService


def register(routes: RouteGroup, service: DeptService) -> None:
    @routes.route(
        "POST",
        "/system/dept/create",
        require_permission("system:dept:create"),
        summary="创建部门",
        body=DeptSaveReqVO,
        result=int,
    )
    async def create_dept(request: Request) -> Response:
        req = await bind_json(request, DeptSaveReqVO)
        scope, data = await tenant_scope(request), await data_scope(request)
        return success(await service.create_dept(scope, data, operator(request), req))

    @routes.route(
        "PUT",
        "/system/dept/update",
        require_permission("system:dept:update"),
        summary="更新部门",
        body=DeptSaveReqVO,
        result=bool,
    )
    async def update_dept(request: Request) -> Response:
        req = await bind_json(request, DeptSaveReqVO)
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.update_dept(scope, data, operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/dept/delete",
        require_permission("system:dept:delete"),
        summary="删除部门",
        query={"id": int},
        result=bool,
    )
    async def delete_dept(request: Request) -> Response:
        dept_id = required_long(await Params.of(request), "id")
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.delete_dept(scope, data, operator(request), dept_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/dept/delete-list",
        require_permission("system:dept:delete"),
        summary="批量删除部门",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_dept_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        scope, data = await tenant_scope(request), await data_scope(request)
        await service.delete_dept_list(scope, data, operator(request), ids)
        return success(True)

    @routes.route(
        "GET",
        "/system/dept/list",
        require_permission("system:dept:query"),
        summary="获取部门列表",
        query={"name": str | None, "status": int | None},
        result=list[DeptRespVO],
    )
    async def get_dept_list(request: Request) -> Response:
        """DeptListReqVO 没有 @Valid，只做类型转换。"""
        binder = await QueryBinder.of(request)
        name, status = binder.string("name"), binder.int32("status")
        binder.check()
        scope, data = await tenant_scope(request), await data_scope(request)
        rows = await service.get_dept_list(scope, data, name, status)
        return success([DeptRespVO.of(row) for row in rows])

    async def simple_list(request: Request) -> Response:
        scope, data = await tenant_scope(request), await data_scope(request)
        rows = await service.get_dept_list(scope, data, None, STATUS_ENABLE)
        return success([DeptSimpleRespVO.of(row) for row in rows])

    @routes.route(
        "GET",
        "/system/dept/list-all-simple",
        AUTHENTICATED,
        summary="获取部门精简信息列表",
        result=list[DeptSimpleRespVO],
    )
    async def get_simple_dept_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "GET", "/system/dept/simple-list", AUTHENTICATED, summary="获取部门精简信息列表", result=list[DeptSimpleRespVO]
    )
    async def get_simple_dept_list(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "GET",
        "/system/dept/get",
        require_permission("system:dept:query"),
        summary="获得部门信息",
        query={"id": int},
        result=DeptRespVO,
    )
    async def get_dept(request: Request) -> Response:
        dept_id = required_long(await Params.of(request), "id")
        scope, data = await tenant_scope(request), await data_scope(request)
        row = await service.get_dept(scope, data, dept_id)
        return success(DeptRespVO.of(row) if row is not None else None)
