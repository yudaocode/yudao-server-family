"""用户 App - 地区树（AppAreaController#getAreaTree）：@PermitAll、不忽略租户；管理端令牌访问 /app-api 为 403。"""

from __future__ import annotations

import httpx
from fastapi import FastAPI

from app.framework.web.errors import SystemExceptionMiddleware, install_exception_handlers
from app.framework.web.routing import RouteGroup
from app.system.ip import router as area_router
from tests.framework.test_web_routes import FakeBackend, auth, result


def build_app() -> FastAPI:
    app = FastAPI(redirect_slashes=False)
    admin = RouteGroup("/admin-api")
    area_router.register(admin)
    app_routes = RouteGroup("/app-api")
    area_router.register_app(app_routes)
    app.include_router(admin.router)
    app.include_router(app_routes.router)
    app.state.route_group = admin
    app.state.security_backend = FakeBackend()
    install_exception_handlers(app)
    app.add_middleware(SystemExceptionMiddleware)
    return app


async def test_app_area_tree_is_permit_all_but_needs_tenant() -> None:
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=build_app()), base_url="http://testserver")
    admin_tree = (await client.get("/admin-api/system/area/tree", headers=auth("admin-t1"))).json()
    assert admin_tree["code"] == 0 and len(admin_tree["data"]) == 34
    assert (await client.get("/app-api/system/area/tree", headers={"tenant-id": "1"})).json() == admin_tree
    assert (await client.get("/app-api/system/area/tree", headers=auth("member-t1"))).json() == admin_tree
    assert (await client.get("/app-api/system/area/tree")).json() == result(400, "请求的租户标识未传递，请进行排查")
    assert (await client.get("/app-api/system/area/tree", headers=auth("admin-t1"))).json() == result(
        403, "没有该操作权限"
    )
    assert (await client.get("/admin-api/system/area/tree")).json() == result(401, "账号未登录")
