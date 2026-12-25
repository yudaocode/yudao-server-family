"""POST /infra/file/upload 的参数绑定（不连库、不写存储）：file 是文本参数时的类型错误，以及它与文件部件、校验的先后。

单个文本的文案与「同时有文件部件时取文件」来自固定 Java 9be291b8 实跑（公共用例 test_infra_file 的
test_file_sent_as_text）；多个文本的 String[] 同 Rust 参照 infra/src/file/handler.rs。
"""

from __future__ import annotations

from typing import BinaryIO, cast

import httpx
import pytest
from fastapi import FastAPI

from app.framework.web.errors import SystemExceptionMiddleware, install_exception_handlers
from app.framework.web.multipart import MultipartMiddleware
from app.framework.web.routing import RouteGroup
from app.infra.file.router import register_file
from app.infra.file.service import FileService
from tests.framework.test_web_routes import FakeBackend, auth, result

PATH = "/admin-api/infra/file/upload"
MULTIPART = {"Content-Type": "multipart/form-data; boundary=b"}
FORM = {"Content-Type": "application/x-www-form-urlencoded"}

TEXT = '--b\r\nContent-Disposition: form-data; name="file"\r\n\r\nSECRET\r\n'
FILE = '--b\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n\r\nabc\r\n'
BAD_DIRECTORY = '--b\r\nContent-Disposition: form-data; name="directory"\r\n\r\n../x\r\n'
OTHER = '--b\r\nContent-Disposition: form-data; name="other"\r\n\r\nx\r\n'
END = "--b--\r\n"

MISSING = result(400, "请求参数不正确:文件附件不能为空")
UPLOADED = result(0, "", "a.txt:abc")


def mismatch(source: str) -> object:
    target = "org.springframework.web.multipart.MultipartFile"
    return result(
        400,
        f"请求参数不正确:Failed to convert property value of type '{source}' to required type '{target}' for property "
        f"'file'; Cannot convert value of type '{source}' to required type '{target}' for property 'file': no matching "
        "editors or conversion strategy found",
    )


class FakeFileService:
    async def create_file(
        self, operator: int | None, content: BinaryIO, size: int, name: str, directory: str | None
    ) -> str:
        return f"{name}:{content.read().decode()}"


@pytest.fixture
async def client() -> httpx.AsyncClient:
    app = FastAPI(redirect_slashes=False)
    routes = RouteGroup()
    register_file(routes, cast(FileService, FakeFileService()))
    app.include_router(routes.router)
    app.state.route_group = routes
    app.state.security_backend = FakeBackend()
    install_exception_handlers(app)
    app.add_middleware(SystemExceptionMiddleware)
    app.add_middleware(MultipartMiddleware)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


@pytest.mark.parametrize(
    ("query", "headers", "body", "expected"),
    [
        pytest.param("", MULTIPART, TEXT + END, mismatch("java.lang.String"), id="text"),
        pytest.param("", MULTIPART, TEXT + TEXT + END, mismatch("java.lang.String[]"), id="two-texts"),
        pytest.param("?file=a", MULTIPART, TEXT + END, mismatch("java.lang.String[]"), id="query-and-text"),
        pytest.param("?file=a", MULTIPART, OTHER + END, mismatch("java.lang.String"), id="query"),
        pytest.param("", FORM, "file=a", mismatch("java.lang.String"), id="urlencoded"),
        pytest.param("", MULTIPART, BAD_DIRECTORY + TEXT + END, mismatch("java.lang.String"), id="before-validation"),
        pytest.param("", MULTIPART, TEXT + FILE + END, UPLOADED, id="text-then-file"),
        pytest.param("", MULTIPART, FILE + TEXT + END, UPLOADED, id="file-then-text"),
        pytest.param("", MULTIPART, OTHER + END, MISSING, id="missing"),
        pytest.param(
            "", MULTIPART, BAD_DIRECTORY + FILE + END, result(400, "请求参数不正确:文件目录不正确"), id="bad-directory"
        ),
    ],
)
async def test_file_binding(
    client: httpx.AsyncClient, query: str, headers: dict[str, str], body: str, expected: object
) -> None:
    response = await client.post(PATH + query, headers={**headers, **auth("admin-t1")}, content=body.encode())
    assert (response.status_code, response.json()) == (200, expected)
