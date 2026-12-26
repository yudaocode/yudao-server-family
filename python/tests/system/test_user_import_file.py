"""用户导入接口缺少文件部件（不连库，用真实的用户路由）：对照 Java UserController#importExcel 的
`@RequestParam("file") MultipartFile file`（9be291b8）。"""

from __future__ import annotations

from typing import ClassVar, cast

import httpx
import pytest
from fastapi import FastAPI

from app.framework.web.errors import SystemExceptionMiddleware, install_exception_handlers
from app.framework.web.multipart import MultipartMiddleware
from app.framework.web.routing import RouteGroup
from app.system.dict.service import DictService
from app.system.user.admin import UserAdminService
from app.system.user.router import register
from tests.framework.test_web_routes import FakeBackend, auth, result


class Backend(FakeBackend):
    grants: ClassVar[dict[tuple[int, int], set[str]]] = {(1, 1): {"system:user:import", "system:user:query"}}


@pytest.fixture
async def client() -> httpx.AsyncClient:
    app = FastAPI(redirect_slashes=False)
    routes = RouteGroup()
    # 下面的请求都在调用 service 之前结束
    register(routes, cast(UserAdminService, None), cast(DictService, None))
    app.include_router(routes.router)
    app.state.route_group = routes
    app.state.security_backend = Backend()
    install_exception_handlers(app)
    app.add_middleware(SystemExceptionMiddleware)
    app.add_middleware(MultipartMiddleware)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


IMPORT = "/admin-api/system/user/import"
MULTIPART = {"Content-Type": "multipart/form-data; boundary=b"}
ROOT, PLAIN, ANONYMOUS = auth("admin-t1"), auth("plain-t1"), {"tenant-id": "1"}
SYSTEM_ERROR = result(500, "系统异常")


def part(name: str, filename: str | None = None) -> str:
    suffix = "" if filename is None else f'; filename="{filename}"'
    return f'--b\r\nContent-Disposition: form-data; name="{name}"{suffix}\r\n\r\nx\r\n--b--\r\n'


def parts(*items: tuple[str, str | None]) -> str:
    body = ""
    for name, filename in items:
        suffix = "" if filename is None else f'; filename="{filename}"'
        body += f'--b\r\nContent-Disposition: form-data; name="{name}"{suffix}\r\n\r\nx\r\n'
    return body + "--b--\r\n"


@pytest.mark.parametrize(
    ("headers", "query", "body", "expected"),
    [
        (ROOT, "", part("other"), SYSTEM_ERROR),
        (ROOT, "", part("file"), SYSTEM_ERROR),
        (ROOT, "", part("files", "a.xlsx"), SYSTEM_ERROR),
        # 参数按声明顺序绑定：先缺文件，再转换 updateSupport，最后判定权限
        (ROOT, "?updateSupport=bad", part("other"), SYSTEM_ERROR),
        (PLAIN, "", part("other"), SYSTEM_ERROR),
        (PLAIN, "", part("file", "a.xlsx"), result(403, "没有该操作权限")),
        (ANONYMOUS, "", part("other"), result(401, "账号未登录")),
    ],
)
async def test_missing_file(
    client: httpx.AsyncClient, headers: dict[str, str], query: str, body: str, expected: object
) -> None:
    response = await client.post(IMPORT + query, headers={**MULTIPART, **headers}, content=body)
    assert (response.status_code, response.json()) == (200, expected)


async def test_not_multipart(client: httpx.AsyncClient) -> None:
    response = await client.post(IMPORT, headers=ROOT, json={})
    assert (response.status_code, response.json()) == (200, SYSTEM_ERROR)


async def test_update_support_file_part_is_type_error(client: httpx.AsyncClient) -> None:
    response = await client.post(
        IMPORT,
        headers={**MULTIPART, **ROOT},
        content=parts(("file", "a.xlsx"), ("updateSupport", "flag.txt")),
    )
    source = "org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile"
    target = "java.lang.Boolean"
    message = (
        f"请求参数类型错误:Method parameter 'updateSupport': Failed to convert value of type '{source}' "
        f"to required type '{target}'; Cannot convert value of type '{source}' to required type '{target}' "
        "for property 'updateSupport': PropertyEditor "
        "[org.springframework.beans.propertyeditors.CustomBooleanEditor] returned inappropriate value "
        f"of type '{source}'"
    )
    assert (response.status_code, response.json()) == (200, result(400, message))


async def test_other_missing_param_unchanged(client: httpx.AsyncClient) -> None:
    response = await client.get("/admin-api/system/user/list", headers=ROOT)
    assert (response.status_code, response.json()) == (200, result(400, "请求参数缺失:ids"))
