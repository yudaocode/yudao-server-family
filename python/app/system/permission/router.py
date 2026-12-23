"""管理后台 - 角色、菜单、权限，对应 Java RoleController、MenuController、PermissionController。"""

from __future__ import annotations

from sqlalchemy import RowMapping
from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.enums import STATUS_ENABLE
from app.framework.common.pojo import PageResult
from app.framework.dict import DictApi, Dicts
from app.framework.excel import Sheet, dict_cell, export_page, integer, long, text, write
from app.framework.security import AUTHENTICATED, require_permission
from app.framework.web.params import QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json, decode_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, login_user, operate_request, operator, tenant_scope
from app.framework.web.validation import validate
from app.system.enums import DICT_TYPE_COMMON_STATUS, DICT_TYPE_DATA_SCOPE
from app.system.permission.grant import PermissionGrantService
from app.system.permission.menu import MenuService
from app.system.permission.role import RoleService
from app.system.permission.schemas import (
    MenuRespVO,
    MenuSaveVO,
    MenuSimpleRespVO,
    PermissionAssignRoleDataScopeReqVO,
    PermissionAssignRoleMenuReqVO,
    PermissionAssignUserRoleReqVO,
    RoleRespVO,
    RoleSaveReqVO,
)
from app.system.permission.service import PermissionService, filter_disable_menus


def register(
    routes: RouteGroup,
    roles: RoleService,
    menus: MenuService,
    permissions: PermissionService,
    grants: PermissionGrantService,
    dicts: DictApi,
) -> None:
    _register_roles(routes, roles, dicts)
    _register_menus(routes, menus)
    _register_permissions(routes, roles, permissions, grants)


def _register_roles(routes: RouteGroup, service: RoleService, dicts: DictApi) -> None:
    @routes.route(
        "POST",
        "/system/role/create",
        require_permission("system:role:create"),
        summary="创建角色",
        body=RoleSaveReqVO,
        result=int,
    )
    async def create_role(request: Request) -> Response:
        req = await bind_json(request, RoleSaveReqVO)
        scope = await tenant_scope(request)
        return success(await service.create_admin_role(scope, operate_request(request), req))

    @routes.route(
        "PUT",
        "/system/role/update",
        require_permission("system:role:update"),
        summary="修改角色",
        body=RoleSaveReqVO,
        result=bool,
    )
    async def update_role(request: Request) -> Response:
        req = await bind_json(request, RoleSaveReqVO)
        scope = await tenant_scope(request)
        await service.update_role(scope, operate_request(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/role/delete",
        require_permission("system:role:delete"),
        summary="删除角色",
        query={"id": int},
        result=bool,
    )
    async def delete_role(request: Request) -> Response:
        role_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        await service.delete_role(scope, operate_request(request), role_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/role/delete-list",
        require_permission("system:role:delete"),
        summary="批量删除角色",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_role_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        scope = await tenant_scope(request)
        await service.delete_role_list(scope, operator(request), ids)
        return success(True)

    @routes.route(
        "GET",
        "/system/role/get",
        require_permission("system:role:query"),
        summary="获得角色信息",
        query={"id": int},
        result=RoleRespVO,
    )
    async def get_role(request: Request) -> Response:
        role_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_role(scope, role_id)
        return success(RoleRespVO.of(row) if row is not None else None)

    async def role_page(request: Request, export: bool) -> PageResult[RowMapping]:
        """绑定 RolePageReqVO，再判定权限、取租户。分页接口没有 @Valid（只做类型转换，分页参数不校验），导出有
        @Validated；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page(validate=export)
        name, code, status = binder.string("name"), binder.string("code"), binder.int32("status")
        create_time = binder.time_range("createTime")
        binder.check()
        scope = await tenant_scope(request)
        page = export_page(page) if export else page
        return await service.get_role_page(scope, page, name, code, status, create_time)

    @routes.route(
        "GET",
        "/system/role/page",
        require_permission("system:role:query"),
        summary="获得角色分页",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "name": str | None,
            "code": str | None,
            "status": int | None,
        },
        result=PageResult[RoleRespVO],
    )
    async def get_role_page(request: Request) -> Response:
        result = await role_page(request, False)
        return success(result.map(RoleRespVO.of).to_wire())

    @routes.route(
        "GET",
        "/system/role/export-excel",
        require_permission("system:role:export"),
        summary="导出角色 Excel",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "name": str | None,
            "code": str | None,
            "status": int | None,
        },
    )
    async def export_role(request: Request) -> Response:
        """RoleController#export：角色数据.xls，工作表「数据」。"""
        result = await role_page(request, True)
        lookup = Dicts(dicts)
        sheet = Sheet("数据", "角色序号", "角色名称", "角色标志", "角色排序", "角色状态", "数据范围")
        for row in result.items:
            sheet.add(
                long(row["id"]),
                text(row["name"]),
                text(row["code"]),
                integer(row["sort"]),
                await dict_cell(lookup, DICT_TYPE_COMMON_STATUS, row["status"]),
                await dict_cell(lookup, DICT_TYPE_DATA_SCOPE, row["data_scope"]),
            )
        return await write("角色数据.xls", sheet)

    async def simple_list(request: Request) -> Response:
        scope = await tenant_scope(request)
        return success([RoleRespVO.of(row) for row in await service.get_simple_role_list(scope)])

    @routes.route(
        "GET", "/system/role/list-all-simple", AUTHENTICATED, summary="获取角色精简信息列表", result=list[RoleRespVO]
    )
    async def get_simple_role_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "GET", "/system/role/simple-list", AUTHENTICATED, summary="获取角色精简信息列表", result=list[RoleRespVO]
    )
    async def get_simple_role_list(request: Request) -> Response:
        return await simple_list(request)


def _register_menus(routes: RouteGroup, service: MenuService) -> None:
    @routes.route(
        "POST",
        "/system/menu/create",
        require_permission("system:menu:create"),
        summary="创建菜单",
        body=MenuSaveVO,
        result=int,
    )
    async def create_menu(request: Request) -> Response:
        req = await bind_json(request, MenuSaveVO)
        await authorize(request)
        return success(await service.create_menu(operator(request), req))

    @routes.route(
        "PUT",
        "/system/menu/update",
        require_permission("system:menu:update"),
        summary="修改菜单",
        body=MenuSaveVO,
        result=bool,
    )
    async def update_menu(request: Request) -> Response:
        req = await bind_json(request, MenuSaveVO)
        await authorize(request)
        await service.update_menu(operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/menu/delete",
        require_permission("system:menu:delete"),
        summary="删除菜单",
        query={"id": int},
        result=bool,
    )
    async def delete_menu(request: Request) -> Response:
        menu_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        await service.delete_menu(scope, operator(request), menu_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/menu/delete-list",
        require_permission("system:menu:delete"),
        summary="批量删除菜单",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_menu_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        scope = await tenant_scope(request)
        await service.delete_menu_list(scope, operator(request), ids)
        return success(True)

    async def menus_by_tenant(request: Request, name: str | None, status: int | None) -> list[RowMapping]:
        scope = await tenant_scope(request)
        user = login_user(request)
        if user is None:
            raise RuntimeError("菜单列表需要登录用户")
        return await service.get_menu_list_by_tenant(scope, user.id, user.tenant_id, name, status)

    @routes.route(
        "GET",
        "/system/menu/list",
        require_permission("system:menu:query"),
        summary="获取菜单列表",
        query={"name": str | None, "status": int | None},
        result=list[MenuRespVO],
    )
    async def get_menu_list(request: Request) -> Response:
        """MenuListReqVO 没有 @Valid，只做类型转换。"""
        binder = await QueryBinder.of(request)
        name, status = binder.string("name"), binder.int32("status")
        binder.check()
        rows = await menus_by_tenant(request, name, status)
        return success([MenuRespVO.of(row) for row in rows])

    async def simple_list(request: Request) -> Response:
        rows = filter_disable_menus(await menus_by_tenant(request, None, STATUS_ENABLE))
        return success([MenuSimpleRespVO.of(row) for row in rows])

    @routes.route(
        "GET",
        "/system/menu/list-all-simple",
        AUTHENTICATED,
        summary="获取菜单精简信息列表",
        result=list[MenuSimpleRespVO],
    )
    async def get_simple_menu_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "GET", "/system/menu/simple-list", AUTHENTICATED, summary="获取菜单精简信息列表", result=list[MenuSimpleRespVO]
    )
    async def get_simple_menu_list(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "GET",
        "/system/menu/get",
        require_permission("system:menu:query"),
        summary="获取菜单信息",
        query={"id": int},
        result=MenuRespVO,
    )
    async def get_menu(request: Request) -> Response:
        menu_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_menu(menu_id)
        return success(MenuRespVO.of(row) if row is not None else None)


def _register_permissions(
    routes: RouteGroup, roles: RoleService, service: PermissionService, grants: PermissionGrantService
) -> None:
    assign_role_menu_permission = require_permission("system:permission:assign-role-menu")
    assign_user_role_permission = require_permission("system:permission:assign-user-role")

    @routes.route(
        "GET",
        "/system/permission/list-role-menus",
        assign_role_menu_permission,
        summary="获得角色拥有的菜单编号",
        query={"roleId": int},
        result=list[int],
    )
    async def get_role_menu_list(request: Request) -> Response:
        role_id = required_long(await Params.of(request), "roleId")
        scope = await tenant_scope(request)
        return success(await service.get_role_menu_ids(scope, role_id))

    @routes.route(
        "POST",
        "/system/permission/assign-role-menu",
        assign_role_menu_permission,
        summary="赋予角色菜单",
        body=PermissionAssignRoleMenuReqVO,
        result=bool,
    )
    async def assign_role_menu(request: Request) -> Response:
        req = await bind_json(request, PermissionAssignRoleMenuReqVO)
        assert req.role_id is not None
        scope = await tenant_scope(request)
        await grants.assign_role_menu_in_tenant(scope, operator(request), req.role_id, req.menu_ids)
        return success(True)

    @routes.route(
        "POST",
        "/system/permission/assign-role-data-scope",
        require_permission("system:permission:assign-role-data-scope"),
        summary="赋予角色数据权限",
        body=PermissionAssignRoleDataScopeReqVO,
        result=bool,
    )
    async def assign_role_data_scope(request: Request) -> Response:
        req = await decode_json(request, PermissionAssignRoleDataScopeReqVO)
        validate(req)
        assert req.role_id is not None and req.data_scope is not None
        scope = await tenant_scope(request)
        # 先校验角色（内置角色报错），null 成员照 Java 原样保存
        await roles.update_role_data_scope(
            scope, operator(request), req.role_id, req.data_scope, req.data_scope_dept_ids
        )
        return success(True)

    @routes.route(
        "GET",
        "/system/permission/list-user-roles",
        assign_user_role_permission,
        summary="获得管理员拥有的角色编号",
        query={"userId": int},
        result=list[int],
    )
    async def list_user_roles(request: Request) -> Response:
        user_id = required_long(await Params.of(request), "userId")
        scope = await tenant_scope(request)
        return success(await service.get_user_role_ids(scope, user_id))

    @routes.route(
        "POST",
        "/system/permission/assign-user-role",
        assign_user_role_permission,
        summary="赋予用户角色",
        body=PermissionAssignUserRoleReqVO,
        result=bool,
    )
    async def assign_user_role(request: Request) -> Response:
        req = await bind_json(request, PermissionAssignUserRoleReqVO)
        assert req.user_id is not None
        scope = await tenant_scope(request)
        await grants.assign_admin_user_role(scope, operator(request), req.user_id, req.role_ids)
        return success(True)
