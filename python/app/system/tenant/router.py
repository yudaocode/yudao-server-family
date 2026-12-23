"""管理后台 - 租户、租户套餐，对应 Java TenantController、TenantPackageController。

登录前用到的三个接口是 @PermitAll + @TenantIgnore；其余接口访问的是 @TenantIgnore 的表，绑定参数后只判定权限码、
不取租户作用域。
"""

from __future__ import annotations

from sqlalchemy import RowMapping
from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.enums import STATUS_DISABLE, STATUS_ENABLE
from app.framework.common.exception import invalid_param
from app.framework.common.pojo import PageResult
from app.framework.dict import DictApi, Dicts
from app.framework.excel import Sheet, date_time, dict_cell, export_page, long, text, write
from app.framework.security import AUTHENTICATED, PERMIT_ALL_TENANT_IGNORE, require_permission
from app.framework.web.params import FORMAT_FIRST, QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json, request_param
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, operate_request, operator
from app.framework.web.validation import full_match_ascii
from app.system.enums import DICT_TYPE_COMMON_STATUS
from app.system.tenant.admin import TenantAdminService
from app.system.tenant.schemas import (
    WEBSITE_PATTERN,
    AppTenantRespVO,
    TenantPackageRespVO,
    TenantPackageSaveReqVO,
    TenantPackageSimpleRespVO,
    TenantRespVO,
    TenantSaveReqVO,
)
from app.system.tenant.service import TenantService


def register(routes: RouteGroup, service: TenantService, admin: TenantAdminService, dicts: DictApi) -> None:
    _register_login(routes, service)
    _register_tenants(routes, admin, dicts)
    _register_packages(routes, admin)


def _register_login(routes: RouteGroup, service: TenantService) -> None:
    @routes.route(
        "GET",
        "/system/tenant/get-id-by-name",
        PERMIT_ALL_TENANT_IGNORE,
        summary="使用租户名，获得租户编号",
        query={"name": str},
        result=int,
    )
    async def get_tenant_id_by_name(request: Request) -> Response:
        name = await request_param(request, "name")
        tenant = await service.get_tenant_by_name(name)
        return success(tenant["id"] if tenant is not None else None)

    @routes.route(
        "GET",
        "/system/tenant/simple-list",
        PERMIT_ALL_TENANT_IGNORE,
        summary="获取租户精简信息列表",
        result=list[TenantRespVO],
    )
    async def get_tenant_simple_list(request: Request) -> Response:
        tenants = await service.get_tenant_list_by_status(STATUS_ENABLE)
        return success([TenantRespVO(id=row["id"], name=row["name"]) for row in tenants])

    @routes.route(
        "GET",
        "/system/tenant/get-by-website",
        PERMIT_ALL_TENANT_IGNORE,
        summary="使用域名，获得租户信息",
        query={"website": str},
        result=TenantRespVO,
    )
    async def get_tenant_by_website(request: Request) -> Response:
        tenant = await _tenant_by_website(request, service)
        if tenant is None:
            return success(None)
        return success(TenantRespVO(id=tenant["id"], name=tenant["name"]))


def register_app(routes: RouteGroup, service: TenantService) -> None:
    @routes.route(
        "GET",
        "/system/tenant/get-by-website",
        PERMIT_ALL_TENANT_IGNORE,
        summary="使用域名，获得租户信息",
        query={"website": str},
        result=AppTenantRespVO,
    )
    async def get_app_tenant_by_website(request: Request) -> Response:
        tenant = await _tenant_by_website(request, service)
        if tenant is None:
            return success(None)
        return success(AppTenantRespVO(id=tenant["id"], name=tenant["name"]))


async def _tenant_by_website(request: Request, service: TenantService) -> RowMapping | None:
    website = await request_param(request, "website")
    if not full_match_ascii(WEBSITE_PATTERN, website):
        raise invalid_param("网站域名格式不正确")
    tenant = await service.get_tenant_by_website(website)
    if tenant is not None and tenant["status"] == STATUS_DISABLE:
        return None
    return tenant


def _register_tenants(routes: RouteGroup, admin: TenantAdminService, dicts: DictApi) -> None:
    @routes.route(
        "POST",
        "/system/tenant/create",
        require_permission("system:tenant:create"),
        summary="创建租户",
        body=TenantSaveReqVO,
        result=int,
    )
    async def create_tenant(request: Request) -> Response:
        req = await bind_json(request, TenantSaveReqVO)
        await authorize(request)
        return success(await admin.create_tenant(operate_request(request), req))

    @routes.route(
        "PUT",
        "/system/tenant/update",
        require_permission("system:tenant:update"),
        summary="更新租户",
        body=TenantSaveReqVO,
        result=bool,
    )
    async def update_tenant(request: Request) -> Response:
        req = await bind_json(request, TenantSaveReqVO)
        await authorize(request)
        await admin.update_tenant(operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/tenant/delete",
        require_permission("system:tenant:delete"),
        summary="删除租户",
        query={"id": int},
        result=bool,
    )
    async def delete_tenant(request: Request) -> Response:
        tenant_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await admin.delete_tenant(operator(request), tenant_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/tenant/delete-list",
        require_permission("system:tenant:delete"),
        summary="批量删除租户",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_tenant_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await admin.delete_tenant_list(operator(request), ids)
        return success(True)

    @routes.route(
        "GET",
        "/system/tenant/get",
        require_permission("system:tenant:query"),
        summary="获得租户",
        query={"id": int},
        result=TenantRespVO,
    )
    async def get_tenant(request: Request) -> Response:
        tenant_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await admin.get_tenant(tenant_id)
        return success(None if row is None else TenantRespVO.of(row))

    async def tenant_page(request: Request, export: bool) -> PageResult[RowMapping]:
        """@Valid TenantPageReqVO，再判定权限；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        name, contact_name = binder.string("name"), binder.string("contactName")
        contact_mobile, status = binder.string("contactMobile"), binder.int32("status")
        create_time = binder.time_range("createTime", FORMAT_FIRST)
        binder.check()
        await authorize(request)
        return await admin.get_tenant_page(
            export_page(page) if export else page,
            name=name,
            contact_name=contact_name,
            contact_mobile=contact_mobile,
            status=status,
            create_time=create_time,
        )

    @routes.route(
        "GET",
        "/system/tenant/page",
        require_permission("system:tenant:query"),
        summary="获得租户分页",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "name": str | None,
            "contactName": str | None,
            "contactMobile": str | None,
            "status": int | None,
        },
        result=PageResult[TenantRespVO],
    )
    async def get_tenant_page(request: Request) -> Response:
        result = await tenant_page(request, False)
        return success(result.map(TenantRespVO.of).to_wire())

    @routes.route(
        "GET",
        "/system/tenant/export-excel",
        require_permission("system:tenant:export"),
        summary="导出租户 Excel",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "name": str | None,
            "contactName": str | None,
            "contactMobile": str | None,
            "status": int | None,
        },
    )
    async def export_tenant(request: Request) -> Response:
        """TenantController#exportTenantExcel：租户.xls，工作表「数据」。"""
        result = await tenant_page(request, True)
        lookup = Dicts(dicts)
        sheet = Sheet("数据", "租户编号", "租户名", "联系人", "联系手机", "状态", "创建时间")
        for row in result.items:
            sheet.add(
                long(row["id"]),
                text(row["name"]),
                text(row["contact_name"]),
                text(row["contact_mobile"]),
                await dict_cell(lookup, DICT_TYPE_COMMON_STATUS, row["status"]),
                date_time(row["create_time"]),
            )
        return await write("租户.xls", sheet)


def _register_packages(routes: RouteGroup, admin: TenantAdminService) -> None:
    async def bind_package(request: Request) -> TenantPackageSaveReqVO:
        req = await bind_json(request, TenantPackageSaveReqVO)
        await authorize(request)
        return req

    @routes.route(
        "POST",
        "/system/tenant-package/create",
        require_permission("system:tenant-package:create"),
        summary="创建租户套餐",
        body=TenantPackageSaveReqVO,
        result=int,
    )
    async def create_tenant_package(request: Request) -> Response:
        req = await bind_package(request)
        return success(await admin.create_tenant_package(operator(request), req))

    @routes.route(
        "PUT",
        "/system/tenant-package/update",
        require_permission("system:tenant-package:update"),
        summary="更新租户套餐",
        body=TenantPackageSaveReqVO,
        result=bool,
    )
    async def update_tenant_package(request: Request) -> Response:
        req = await bind_package(request)
        await admin.update_tenant_package(operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/tenant-package/delete",
        require_permission("system:tenant-package:delete"),
        summary="删除租户套餐",
        query={"id": int},
        result=bool,
    )
    async def delete_tenant_package(request: Request) -> Response:
        package_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await admin.delete_tenant_package(operator(request), package_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/tenant-package/delete-list",
        require_permission("system:tenant-package:delete"),
        summary="批量删除租户套餐",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_tenant_package_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        # null 成员按 package_id = NULL 计数为 0、按 id IN (NULL) 匹配不到行
        await admin.delete_tenant_package_list(operator(request), ids.values)
        return success(True)

    @routes.route(
        "GET",
        "/system/tenant-package/get",
        require_permission("system:tenant-package:query"),
        summary="获得租户套餐",
        query={"id": int},
        result=TenantPackageRespVO,
    )
    async def get_tenant_package(request: Request) -> Response:
        package_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await admin.get_tenant_package(package_id)
        return success(None if row is None else TenantPackageRespVO.of(row))

    @routes.route(
        "GET",
        "/system/tenant-package/page",
        require_permission("system:tenant-package:query"),
        summary="获得租户套餐分页",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "name": str | None,
            "status": int | None,
            "remark": str | None,
        },
        result=PageResult[TenantPackageRespVO],
    )
    async def get_tenant_package_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        name, status, remark = binder.string("name"), binder.int32("status"), binder.string("remark")
        create_time = binder.time_range("createTime", FORMAT_FIRST)
        binder.check()
        await authorize(request)
        result = await admin.get_tenant_package_page(
            page, name=name, status=status, remark=remark, create_time=create_time
        )
        return success(result.map(TenantPackageRespVO.of).to_wire())

    async def simple_list(request: Request) -> Response:
        rows = await admin.get_tenant_package_list_by_status(STATUS_ENABLE)
        return success([TenantPackageSimpleRespVO.of(row) for row in rows])

    @routes.route(
        "GET",
        "/system/tenant-package/get-simple-list",
        AUTHENTICATED,
        summary="获取租户套餐精简信息列表",
        result=list[TenantPackageSimpleRespVO],
    )
    async def get_tenant_package_simple_list(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "GET",
        "/system/tenant-package/simple-list",
        AUTHENTICATED,
        summary="获取租户套餐精简信息列表",
        result=list[TenantPackageSimpleRespVO],
    )
    async def get_simple_tenant_package_list(request: Request) -> Response:
        return await simple_list(request)
