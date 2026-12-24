"""framework.web 的路由守卫与异常处理（不连库，SecurityBackend 用内存实现）：断言 HTTP 状态、code 与 msg，
以及 Java 的判定顺序（登录 → 租户 → 参数校验 → 权限码）。"""

from datetime import UTC, datetime, timedelta
from typing import ClassVar

import httpx
import pytest
from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.exception import ServiceException
from app.framework.security import PERMIT_ALL, PERMIT_ALL_TENANT_IGNORE, LoginUser, require_permission
from app.framework.web.cors import CorsMiddleware
from app.framework.web.errors import SystemExceptionMiddleware, install_exception_handlers
from app.framework.web.request import bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import tenant_scope
from app.system.auth.schemas import AuthLoginReqVO

FUTURE = datetime.now(UTC) + timedelta(hours=1)


class FakeBackend:
    users: ClassVar[dict[str, LoginUser]] = {
        "admin-t1": LoginUser(id=1, user_type=2, tenant_id=1, expires_time=FUTURE),
        "plain-t1": LoginUser(id=2, user_type=2, tenant_id=1, expires_time=FUTURE),
        "member-t1": LoginUser(id=3, user_type=1, tenant_id=1, expires_time=FUTURE),
    }
    grants: ClassVar[dict[tuple[int, int], set[str]]] = {(1, 1): {"demo:query", "system:tenant:visit"}}

    async def check_access_token(self, token: str) -> LoginUser:
        if token not in self.users:
            raise ServiceException(401, "访问令牌不存在")
        return self.users[token]

    async def valid_tenant(self, tenant_id: int) -> None:
        if tenant_id == 3:
            raise ServiceException(1_002_015_001, "名字为【t3】的租户已被禁用")
        if tenant_id not in (1, 2):
            raise ServiceException(1_002_015_000, "租户不存在")

    async def has_any_permissions(self, user: LoginUser, tenant_id: int, permissions: tuple[str, ...]) -> bool:
        return bool(self.grants.get((user.id, tenant_id), set()) & set(permissions))


def build_app() -> FastAPI:
    # 与 app.main.create_app 一致关闭尾斜杠重定向（tests/test_main.py 校验装配）
    app = FastAPI(redirect_slashes=False)
    routes = RouteGroup()

    @routes.route("GET", "/demo/open", PERMIT_ALL)
    async def open_endpoint(request: Request) -> Response:
        return success((await tenant_scope(request)).tenant_id)

    @routes.route("GET", "/demo/ignore", PERMIT_ALL_TENANT_IGNORE)
    async def ignore_endpoint(request: Request) -> Response:
        return success((await tenant_scope(request)).is_ignore)

    @routes.route("POST", "/demo/protected", require_permission("demo:query"))
    async def protected(request: Request) -> Response:
        req = await bind_json(request, AuthLoginReqVO)
        scope = await tenant_scope(request)
        return success({"tenant": scope.tenant_id, "username": req.username})

    @routes.route("GET", "/demo/boom", PERMIT_ALL)
    async def boom(request: Request) -> Response:
        raise RuntimeError("内部错误")

    app.include_router(routes.router)
    app.state.route_group = routes
    app.state.security_backend = FakeBackend()
    install_exception_handlers(app)
    app.add_middleware(SystemExceptionMiddleware)
    app.add_middleware(CorsMiddleware)
    return app


@pytest.fixture
async def client() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=build_app())
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


def result(code: int, msg: str, data: object = None) -> dict[str, object]:
    return {"code": code, "data": data, "msg": msg}


def auth(token: str, tenant: int | None = 1, **extra: str) -> dict[str, str]:
    headers = {"Authorization": "Bearer " + token, **extra}
    if tenant is not None:
        headers["tenant-id"] = str(tenant)
    return headers


BODY = {"username": "admin", "password": "admin123"}


async def test_permit_all_requires_tenant_and_validates_it(client: httpx.AsyncClient) -> None:
    response = await client.get("/admin-api/demo/open")
    assert (response.status_code, response.json()) == (200, result(400, "请求的租户标识未传递，请进行排查"))
    assert (await client.get("/admin-api/demo/open", headers={"tenant-id": "2"})).json() == result(0, "", 2)
    assert (await client.get("/admin-api/demo/open", headers={"tenant-id": "3"})).json() == result(
        1_002_015_001, "名字为【t3】的租户已被禁用"
    )
    assert (await client.get("/admin-api/demo/open", headers={"tenant-id": "x"})).json()["code"] == 400
    # 已登录不带租户头时取令牌的租户；跨租户 403
    assert (await client.get("/admin-api/demo/open", headers=auth("admin-t1", None))).json() == result(0, "", 1)
    assert (await client.get("/admin-api/demo/open", headers=auth("admin-t1", 2))).json() == result(
        403, "您无权访问该租户的数据"
    )
    assert (await client.get("/admin-api/demo/ignore", headers=auth("admin-t1", 2))).json() == result(
        403, "您无权访问该租户的数据"
    )
    assert (await client.get("/admin-api/demo/ignore")).json() == result(0, "", True)


async def test_order_login_then_params_then_permission(client: httpx.AsyncClient) -> None:
    path = "/admin-api/demo/protected"
    assert (await client.post(path, json=BODY)).json() == result(401, "账号未登录")
    assert (await client.post(path, json=BODY, headers=auth("unknown"))).json() == result(401, "账号未登录")
    # 参数错误先于权限判定
    response = await client.post(path, json={"username": "ab", "password": "admin123"}, headers=auth("plain-t1"))
    assert (response.status_code, response.json()) == (200, result(400, "请求参数不正确:账号长度为 4-30 位"))
    assert (await client.post(path, json=BODY, headers=auth("plain-t1"))).json() == result(403, "没有该操作权限")
    assert (await client.post(path, json=BODY, headers=auth("admin-t1"))).json() == result(
        0, "", {"tenant": 1, "username": "admin"}
    )
    # 管理端路径不接受会员令牌
    assert (await client.post(path, json=BODY, headers=auth("member-t1"))).json() == result(403, "没有该操作权限")


async def test_visit_tenant(client: httpx.AsyncClient) -> None:
    path = "/admin-api/demo/protected"
    visited = await client.post(path, json=BODY, headers=auth("admin-t1", **{"visit-tenant-id": "2"}))
    assert visited.json() == result(0, "", {"tenant": 2, "username": "admin"})
    denied = await client.post(path, json=BODY, headers=auth("plain-t1", **{"visit-tenant-id": "2"}))
    assert denied.json() == result(403, "您无权切换租户")


async def test_body_errors(client: httpx.AsyncClient) -> None:
    path = "/admin-api/demo/protected"
    headers = auth("admin-t1")
    response = await client.post(path, content=b"x", headers={**headers, "Content-Type": "text/plain"})
    assert response.json() == result(400, "请求类型不正确:Content-Type 'text/plain' is not supported")
    response = await client.post(path, headers={**headers, "Content-Type": "application/json"})
    assert response.json() == result(400, "请求参数类型错误: request body 缺失")
    response = await client.post(path, content=b"{", headers={**headers, "Content-Type": "application/json"})
    assert (response.status_code, response.json()) == (200, result(500, "系统异常"))
    response = await client.post(path, json={"username": "admin", "password": {"x": 1}}, headers=headers)
    assert response.json() == result(400, "请求参数类型错误:password")
    assert (await client.get("/admin-api/demo/boom", headers={"tenant-id": "1"})).json() == result(500, "系统异常")


async def test_body_without_content_type(client: httpx.AsyncClient) -> None:
    """Spring readWithMessageConverters：没有 Content-Type 且没有请求体按「请求体缺失」；有请求体时 POST 按 415
    （application/octet-stream）。"""
    path = "/admin-api/demo/protected"
    headers = auth("admin-t1")
    empty = await client.post(path, content=b"", headers=headers)
    assert empty.json() == result(400, "请求参数类型错误: request body 缺失")
    body = await client.post(path, content=b'{"username":"admin"}', headers=headers)
    assert body.json() == result(400, "请求类型不正确:Content-Type 'application/octet-stream' is not supported")
    empty_type = await client.post(path, content=b"", headers={**headers, "Content-Type": ""})
    assert empty_type.json() == result(400, "请求参数类型错误: request body 缺失")


async def test_trailing_slash_is_not_redirected(client: httpx.AsyncClient) -> None:
    """Spring 6 不匹配尾斜杠：按不存在的路径处理（先登录校验），不做 307 重定向。"""
    response = await client.get("/admin-api/demo/open/", headers={"tenant-id": "1"})
    assert (response.status_code, response.json()) == (200, result(401, "账号未登录"))
    response = await client.get("/admin-api/demo/open/", headers=auth("admin-t1"))
    assert (response.status_code, response.json()) == (200, result(404, "请求地址不存在:admin-api/demo/open"))


async def test_token_parameter_uses_first_exact_value(client: httpx.AsyncClient) -> None:
    """Servlet getParameter：取同名参数的第一个值，不认 token[]。"""
    path = "/admin-api/demo/protected"
    first = await client.post(path + "?token=admin-t1&token=unknown", json=BODY, headers={"tenant-id": "1"})
    assert first.json() == result(0, "", {"tenant": 1, "username": "admin"})
    second = await client.post(path + "?token=unknown&token=admin-t1", json=BODY, headers={"tenant-id": "1"})
    assert second.json() == result(401, "账号未登录")
    bracket = await client.post(path + "?token[]=admin-t1", json=BODY, headers={"tenant-id": "1"})
    assert bracket.json() == result(401, "账号未登录")


async def test_unknown_route_method_and_head(client: httpx.AsyncClient) -> None:
    assert (await client.get("/admin-api/none")).json() == result(401, "账号未登录")
    assert (await client.get("/admin-api/none", headers=auth("admin-t1"))).json() == result(
        404, "请求地址不存在:admin-api/none"
    )
    assert (await client.get("/admin-api/none", headers=auth("admin-t1", 2))).json() == result(
        403, "您无权访问该租户的数据"
    )
    assert (await client.get("/admin-api/demo/protected", headers=auth("admin-t1"))).json() == result(
        405, "请求方法不正确:Request method 'GET' is not supported"
    )
    # GET 路由接受 HEAD，但 @PermitAll 不覆盖 HEAD
    assert (await client.head("/admin-api/demo/open", headers={"tenant-id": "1"})).status_code == 200
    head = await client.head("/admin-api/demo/open", headers=auth("admin-t1"))
    assert head.status_code == 200 and head.headers["content-type"] == "application/json"


async def test_cors(client: httpx.AsyncClient) -> None:
    response = await client.options(
        "/admin-api/demo/protected",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type, tenant-id",
        },
    )
    assert response.status_code == 200 and response.content == b""
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert response.headers["access-control-allow-credentials"] == "true"
    assert response.headers["access-control-allow-methods"] == "POST"
    assert response.headers["access-control-allow-headers"] == "content-type,tenant-id"
    assert "access-control-max-age" not in response.headers
    simple = await client.get("/admin-api/demo/open", headers={"Origin": "http://localhost:3000", "tenant-id": "1"})
    assert simple.headers["access-control-allow-origin"] == "http://localhost:3000"
    # 不是跨域的请求也带 Vary，不带其它跨域响应头
    plain = await client.get("/admin-api/demo/open")
    vary = "Origin, Access-Control-Request-Method, Access-Control-Request-Headers"
    assert simple.headers["vary"] == plain.headers["vary"] == vary
    assert not [name for name in plain.headers if name.startswith("access-control-")]
    assert simple.json() == result(0, "", 1)
