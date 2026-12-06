"""管理后台 - 租户（登录前用到的三个接口），对应 Java TenantController；三者都是 @PermitAll + @TenantIgnore。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.exception import invalid_param
from app.framework.web.request import request_param
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import PERMIT_ALL_TENANT_IGNORE
from app.framework.web.validation import java_matches
from app.system.error_code import STATUS_DISABLE, STATUS_ENABLE
from app.system.tenant.schemas import WEBSITE_PATTERN, TenantRespVO
from app.system.tenant.service import TenantService


def register(routes: RouteGroup, service: TenantService) -> None:
    @routes.route("GET", "/system/tenant/get-id-by-name", PERMIT_ALL_TENANT_IGNORE, summary="使用租户名，获得租户编号")
    async def get_tenant_id_by_name(request: Request) -> Response:
        name = await request_param(request, "name")
        tenant = await service.get_tenant_by_name(name)
        return success(tenant["id"] if tenant is not None else None)

    @routes.route("GET", "/system/tenant/simple-list", PERMIT_ALL_TENANT_IGNORE, summary="获取租户精简信息列表")
    async def get_tenant_simple_list(request: Request) -> Response:
        tenants = await service.get_tenant_list_by_status(STATUS_ENABLE)
        return success([TenantRespVO(id=row["id"], name=row["name"]) for row in tenants])

    @routes.route("GET", "/system/tenant/get-by-website", PERMIT_ALL_TENANT_IGNORE, summary="使用域名，获得租户信息")
    async def get_tenant_by_website(request: Request) -> Response:
        website = await request_param(request, "website")
        if not java_matches(WEBSITE_PATTERN, website):
            raise invalid_param("网站域名格式不正确")
        tenant = await service.get_tenant_by_website(website)
        if tenant is None or tenant["status"] == STATUS_DISABLE:
            return success(None)
        return success(TenantRespVO(id=tenant["id"], name=tenant["name"]))
