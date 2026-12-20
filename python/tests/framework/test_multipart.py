"""multipart/form-data 的解析与失败响应（不连库）。

Content-Disposition 的期望值来自 Go 参照的 Tomcat 10.1.55、Spring 6.2.19 实跑用例（`web/disposition_test.go`、
`spring_disposition_test.go`；`fixtures/spring_filename_probe.jsonl` 原样复制自 Go 的 `web/testdata`，每行
[部件头, getFilename() 或 null, 异常类名或 null]）。
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import Message, Receive

from app.framework.security import PERMIT_ALL, require_permission
from app.framework.web.disposition import form_data_part, spring_disposition_valid, spring_filename
from app.framework.web.errors import SystemExceptionMiddleware, install_exception_handlers
from app.framework.web.multipart import (
    MAX_HEADER_BYTES,
    MAX_ITEM_BYTES,
    MAX_PARTS,
    MAX_POST_SIZE,
    MAX_REQUEST_BYTES,
    MultipartError,
    MultipartForm,
    MultipartMiddleware,
    multipart_form,
    parse_multipart,
)
from app.framework.web.request import Params
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import tenant_scope
from tests.framework.test_web_routes import FakeBackend, auth, result

FIXTURES = Path(__file__).parent / "fixtures"
NBSP = chr(0xA0)
IDEOGRAPHIC_SPACE = chr(0x3000)
REPLACEMENT = chr(0xFFFD)

# (Content-Disposition, 名称, 文件名, 是否文件)；None 表示 Tomcat 跳过
FORM_DATA_CASES: list[tuple[str, tuple[str, str | None, bool] | None]] = [
    ('form-data; name="token"', ("token", None, False)),
    ('FORM-DATA; NAME="token"', ("token", None, False)),
    ("form-dataX; name=a", ("a", None, False)),
    ('attachment; name="a"', None),
    ('inline; name="a"', None),
    ("form-data", None),
    ("form-data; name=", None),
    ('form-data; name=""', None),
    ('form-data; name=" a "', ("a", None, False)),
    ("form-data; name = a b ", ("a b", None, False)),
    ('form-data; name="a;b"', ("a;b", None, False)),
    (r'form-data; name="a\"b"', (r"a\"b", None, False)),
    ("form-data; name=a; name=b", ("b", None, False)),
    ("form-data; name=a; filename", ("a", "", True)),
    ("form-data; name=a; filename=", ("a", "", True)),
    ('form-data; name=a; filename=" x.txt "', ("a", "x.txt", True)),
    ("form-data; name*=UTF-8''%E4%B8%AD%E6%96%87", ("中文", None, False)),
    ('form-data; name="=?UTF-8?B?5Lit5paH?="', ("中文", None, False)),
    ('form-data; name="=?UTF-8?Q?a_b=3D?="', ("a b=", None, False)),
    # Java 按 GBK 解码为「中文」；这里只支持 UTF-8、ISO-8859-1、US-ASCII，保留原值
    ('form-data; name="=?GBK?B?1tDOxA==?="', ("=?GBK?B?1tDOxA==?=", None, False)),
    ('form-data; name="=?UTF-8?X?abc?="', ("=?UTF-8?X?abc?=", None, False)),
    ('form-data; name="x =?UTF-8?B?5Lit?= =?UTF-8?B?5paH?= y"', ("x 中文 y", None, False)),
    ("form-data; name=a;filename=b.txt", ("a", "b.txt", True)),
    ("form-data;name=a", ("a", None, False)),
    ("form-data; Name=a; FileName=f", ("a", "f", True)),
    ("form-data; name=a" + IDEOGRAPHIC_SPACE, ("a", None, False)),
    ("form-data; name=" + NBSP + "a", (NBSP + "a", None, False)),
    # %ZZ 按 0 字节解码，trim 后为空名称
    ("form-data; name*=UTF-8''%ZZ", ("", None, False)),
    ("form-data; name*=x-unknown''abc", ("x-unknown''abc", None, False)),
    ("form-data; name*=ISO-8859-1''%E9", ("é", None, False)),
    (r'form-data; name="a"; filename="C:\\dir\\f.txt"', ("a", r"C:\\dir\\f.txt", True)),
    ("form-data ; name=a", ("a", None, False)),
    ('form-data; name=a b; filename="x;y"', ("a b", "x;y", True)),
    ('form-data; name="=?utf-8?Q?=E4=B8?="', (REPLACEMENT, None, False)),
    ('form-data; name="=?UTF-8?B?5Lit?=abc"', ("中", None, False)),
    ("form-data; name*=UTF-8''a%2", ("a", None, False)),
    ('form-data; name="=?us-ascii?Q?=E9?="', ("é", None, False)),
    # Java：Base64 非法时抛未捕获的 IllegalArgumentException；这里按无法解码保留原值
    ('form-data; name="=?utf-8?B?!!?="', ("=?utf-8?B?!!?=", None, False)),
    ('form-data; name="a', ('"a', None, False)),
    ('form-data; name=a; filename="b', ("a", '"b', True)),
    ('form-data; name="a"b"', ('a"b', None, False)),
]


@pytest.mark.parametrize(("disposition", "expected"), FORM_DATA_CASES)
def test_form_data_part_matches_tomcat(disposition: str, expected: tuple[str, str | None, bool] | None) -> None:
    assert form_data_part(disposition) == expected


# (部件头, 期望能否解析, Java 实跑结果)
SPRING_DISPOSITION_CASES: list[tuple[str, bool, str]] = [
    ('form-data; name="a"', True, "OK"),
    ("form-data; name=a;", True, "OK"),
    ('form-data; name="a";; ', True, "OK"),
    ('form-data; name="a"; filename="x.txt"', True, "OK"),
    ('form-data; name="a"; filename=""', True, "OK"),
    ('form-data; name="a"; filename', False, "ERR IllegalArgumentException"),
    ('form-data; name="a"; foo', False, "ERR IllegalArgumentException"),
    ('form-data; name="a"; foo bar=1', True, "OK"),
    ('form-data; name="a;b"; filename="x;y"', True, "OK"),
    (r'form-data; name="a\"; foo"', True, "OK"),
    ('form-data; name="', False, "ERR StringIndexOutOfBoundsException"),
    ('form-data; name="a"; size=12', True, "OK"),
    ('form-data; name="a"; size=+12', True, "OK"),
    ('form-data; name="a"; size=x', False, "ERR NumberFormatException"),
    ('form-data; name="a"; size=', False, "ERR NumberFormatException"),
    ('form-data; name="a"; size=99999999999999999999', False, "ERR NumberFormatException"),
    ("form-data; name=\"a\"; filename*=UTF-8''%E4%B8%AD.txt", True, "OK"),
    ("form-data; name=\"a\"; filename*=utf8''a.txt", True, "OK"),
    ("form-data; name=\"a\"; filename*=ISO-8859-1'en'a%E9.txt", True, "OK"),
    ("form-data; name=\"a\"; filename*=latin1''a.txt", True, "OK"),
    ("form-data; name=\"a\"; filename*=GBK''a.txt", False, "ERR IllegalArgumentException"),
    ("form-data; name=\"a\"; filename*=US-ASCII''a.txt", False, "ERR IllegalArgumentException"),
    ("form-data; name=\"a\"; filename*=x-unknown''a.txt", False, "ERR UnsupportedCharsetException"),
    ("form-data; name=\"a\"; filename*=''a.txt", False, "ERR IllegalCharsetNameException"),
    ("form-data; name=\"a\"; filename*=UTF-8''a%zz", False, "ERR IllegalArgumentException"),
    ("form-data; name=\"a\"; filename*=UTF-8''a%+1", True, "OK"),
    ("form-data; name=\"a\"; filename*=UTF-8''a%-1", True, "OK"),
    ("form-data; name=\"a\"; filename*=UTF-8''a%2", False, "ERR IllegalArgumentException"),
    ("form-data; name=\"a\"; filename*=UTF-8''a%", False, "ERR IllegalArgumentException"),
    ("form-data; name=\"a\"; filename*=UTF-8''a b", False, "ERR IllegalArgumentException"),
    ("form-data; name=\"a\"; filename*=UTF-8''中", False, "ERR IllegalArgumentException"),
    ('form-data; name="a"; filename*=plain.txt', True, "OK"),
    ('form-data; name="a"; filename*="UTF-8\'\'a.txt"', True, "OK"),
    ('form-data; name="a"; filename*=UTF-8\'a.txt', False, "ERR IllegalArgumentException"),
    ('form-data; name="a"; filename="x"; filename*=GBK\'\'a', False, "ERR IllegalArgumentException"),
    ('form-data; name="a"; filename*=UTF-8\'\'ok.txt; filename="=?UTF-8?B?5?="', True, "OK"),
    ('form-data; name="a"; filename="=?UTF-8?B?5Lit?="', True, "OK"),
    ('form-data; name="a"; filename="=?UTF-8?B?5L?="', True, "OK"),
    ('form-data; name="a"; filename="=?UTF-8?B?5?="', False, "ERR IllegalArgumentException"),
    ('form-data; name="a"; filename="=?UTF-8?B?5Lit==?="', False, "ERR IllegalArgumentException"),
    ('form-data; name="a"; filename="=?UTF-8?B?5Li==?="', False, "ERR IllegalArgumentException"),
    ('form-data; name="a"; filename="=?UTF-8?B?5Li=?="', True, "OK"),
    ('form-data; name="a"; filename="=?UTF-8?B?5L==?="', True, "OK"),
    ('form-data; name="a"; filename="=?UTF-8?B?5L=?="', False, "ERR IllegalArgumentException"),
    ('form-data; name="a"; filename="=?GBK?B?1tA=?="', True, "OK"),
    # 与 Java 不同：JDK 不支持的字符集名 Java 报错，这里无法逐个判定，按支持处理
    ('form-data; name="a"; filename="=?x-unknown?B?YQ==?="', True, "ERR UnsupportedCharsetException"),
    ('form-data; name="a"; filename="=?-x?B?YQ==?="', False, "ERR IllegalCharsetNameException"),
    ('form-data; name="a"; filename="=?UTF-8?Q?a=E4=B8=AD?="', True, "OK"),
    ('form-data; name="a"; filename="=?UTF-8?Q?a=ZZ?="', False, "ERR IllegalArgumentException"),
    ('form-data; name="a"; filename="=?UTF-8?Q?a=E?="', True, "OK"),
    ('form-data; name="a"; filename="=?UTF-8?Q?a_b?="', True, "OK"),
    ('form-data; name="a"; filename="=?bogus"', True, "OK"),
    ('form-data; name="a"; filename="=?UTF-8?B?5Lit?= =?UTF-8?B?5?="', False, "ERR IllegalArgumentException"),
    ("form-dataX; name=a", True, "OK"),
    ("form-data;name=a;filename=b", True, "OK"),
    ('form-data; name=a; creation-date="bad"', True, "OK"),
    ("form-data; name=a; NAME=b; FileName=c", True, "OK"),
    ("form-data; name=a; filename= x ", True, "OK"),
    ("form-data; name=\"a\"; filename*=iso-ir-100''a.txt", True, "OK"),
    ("form-data; name=\"a\"; filename*=819''a.txt", True, "OK"),
    ("form-data; name=\"a\"; filename*=IBM-819''a.txt", True, "OK"),
    ("form-data; name=\"a\"; filename*=ISO_8859-1:1987''a.txt", True, "OK"),
    ("form-data; name=\"a\"; filename*=Iso-Ir-100''a.txt", True, "OK"),
    ("form-data; name=\"a\"; filename*=iso-latin-1''a.txt", False, "ERR UnsupportedCharsetException"),
    ("form-data; name=\"a\"; filename*=latin-1''a.txt", False, "ERR UnsupportedCharsetException"),
    ("form-data; name=\"a\"; filename*=UNICODE-1-1-UTF-8''a.txt", True, "OK"),
    ("form-data; name=\"a\"; filename*=UTF_8''a.txt", False, "ERR UnsupportedCharsetException"),
    ("form-data; name=\"a\"; filename*=ascii7''a.txt", False, "ERR IllegalArgumentException"),
    ("form-data; name=\"a\"; filename*=ANSI_X3.4-1968''a.txt", False, "ERR IllegalArgumentException"),
]


@pytest.mark.parametrize(("header", "expected", "java"), SPRING_DISPOSITION_CASES)
def test_spring_disposition_valid(header: str, expected: bool, java: str) -> None:
    assert spring_disposition_valid(header) is expected, java


def test_spring_filename_matches_java() -> None:
    lines = (FIXTURES / "spring_filename_probe.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 54
    for line in lines:
        header, want, error = json.loads(line)
        if error is not None:
            assert not spring_disposition_valid(header), (header, error)
            continue
        assert spring_disposition_valid(header), header
        got = spring_filename(header)
        if "?GBK?" in header:
            # 已知差异：只支持 UTF-8、ISO-8859-1、US-ASCII，GBK 编码字保留原值
            assert got == header.split('filename="', 1)[1].removesuffix('"'), header
            continue
        assert got == want, header


def _receive(body: bytes) -> Receive:
    """按块交出请求体：小请求体 7 字节一块，覆盖跨块的分隔符；大请求体 64 KiB 一块（接近 uvicorn 的读取粒度）。"""
    chunk = 7 if len(body) < 4096 else 65536
    pieces = [body[i : i + chunk] for i in range(0, len(body), chunk)] or [b""]

    async def receive() -> Message:
        if pieces:
            data = pieces.pop(0)
            return {"type": "http.request", "body": data, "more_body": bool(pieces)}
        return {"type": "http.disconnect"}

    return receive


async def parse(
    body: str | bytes, content_type: str = "multipart/form-data; boundary=b", length: str | None = None
) -> MultipartForm:
    raw = body.encode() if isinstance(body, str) else body
    return await parse_multipart(_receive(raw), content_type, length)


def part(headers: str, content: str) -> str:
    return "--b\r\n" + headers + "\r\n\r\n" + content + "\r\n"


async def test_skips_non_form_data_parts() -> None:
    """只有合法的顶层表单部件是参数或文件：没有 Content-Disposition、attachment、没有 name、嵌套 multipart/mixed 的
    部件跳过且不计部件数；不规范的头不会让请求失败。"""
    body = (
        part("Content-Type: text/plain", "no-disposition")
        + part('Content-Disposition: attachment; name="skip"', "attachment")
        + part('Content-Disposition: form-data; filename="nofield.txt"', "no-name")
        + part(
            'Content-Disposition: form-data; name="nested"\r\nContent-Type: multipart/mixed; boundary=c',
            '--c\r\nContent-Disposition: file; filename="n.txt"\r\n\r\nnested\r\n--c--',
        )
        + part("Content-Disposition: form-data; name=token", "v")
        + part('Content-Disposition: form-data; name="q', "w")
        + part('Content-Disposition: form-data; name="a"; filename=""', "file")
        + part("Content-Disposition: form-data; name=f", "x") * (MAX_PARTS - 3)
    )
    form = await parse(body + "--b--\r\n")
    try:
        assert form.error is None
        params = Params(form.pairs)
        assert params.first("token") == "v"
        assert params.first('"q') == "w"
        assert len(params.all_exact("f")) == MAX_PARTS - 3
        assert len(params.items()) == 3
        assert [(item.field, item.filename, item.size) for item in form.files] == [("a", "", 4)]
        with form.files[0].open() as handle:
            assert handle.read() == b"file"
    finally:
        form.remove_files()
    # 再多一个合法部件就超过上限
    over = await parse(body + part("Content-Disposition: form-data; name=f", "x") + "--b--\r\n")
    assert (over.error, over.pairs, over.files) == (MultipartError.LIMIT, [], [])


async def test_spring_disposition_failure_after_tomcat_limits() -> None:
    bare = '--b\r\nContent-Disposition: form-data; name="a"; filename\r\n\r\nfile\r\n'
    skipped = '--b\r\nContent-Disposition: attachment; name="a"; foo\r\n\r\nx\r\n'
    field = "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n"
    assert (await parse(bare + field + "--b--\r\n")).error is MultipartError.DISPOSITION
    form = await parse(skipped + field + "--b--\r\n")
    assert (form.error, form.pairs) == (None, [("f", "x")])
    # 超限先于 Spring 的解析失败（Tomcat 读完全部部件之后 Spring 才解析）
    assert (await parse(bare + field * MAX_PARTS + "--b--\r\n")).error is MultipartError.LIMIT


@pytest.mark.parametrize(
    ("content_type", "error"),
    [
        ("Multipart/Form-Data; boundary=b", None),
        ('multipart/form-data; boundary="b"', None),
        ("multipart/form-data; boundary=b;", None),
        ("multipart/form-data", MultipartError.BOUNDARY),
        ("multipart/form-data; boundary=", MultipartError.BOUNDARY),
        ("multipart/form-data; boundary=b; boundary=c", MultipartError.BOUNDARY),
        ("multipart/form-data;; boundary", MultipartError.BOUNDARY),
    ],
)
async def test_content_type_boundary(content_type: str, error: MultipartError | None) -> None:
    form = await parse("--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n--b--\r\n", content_type)
    assert form.error is error
    assert form.pairs == ([("f", "x")] if error is None else [])


async def test_declared_length() -> None:
    """Tomcat 按声明的长度预先拒绝超过整包上限的请求，即使实际正文在上限之内；等于上限照常解析。"""
    body = '--b\r\nContent-Disposition: form-data; name="token"\r\n\r\nv\r\n--b--\r\n'
    over = await parse(body, length=str(MAX_REQUEST_BYTES + 1))
    assert (over.error, over.pairs) == (MultipartError.LIMIT, [])
    exact = await parse(body, length=str(MAX_REQUEST_BYTES))
    assert (exact.error, exact.pairs) == (None, [("token", "v")])


async def test_item_header_and_post_size_limits() -> None:
    field = "Content-Disposition: form-data; name=f"
    item = await parse(part(field, "x" * (MAX_ITEM_BYTES + 1)) + "--b--\r\n")
    assert item.error is MultipartError.LIMIT
    file_part = 'Content-Disposition: form-data; name="file"; filename="a.bin"'
    big_file = await parse(part(file_part, "x" * (MAX_ITEM_BYTES + 1)) + "--b--\r\n")
    assert (big_file.error, big_file.files) == (MultipartError.LIMIT, [])
    exact_file = await parse(part(file_part, "x" * MAX_ITEM_BYTES) + "--b--\r\n")
    try:
        assert exact_file.error is None
        assert exact_file.files[0].size == MAX_ITEM_BYTES
    finally:
        exact_file.remove_files()
    # 部件头（含结尾空行）不超过 512 字节
    padding = "X-Pad: "
    header = field + "\r\n" + padding + "p" * (MAX_HEADER_BYTES - len(field) - len(padding) - 6)
    assert len(header) + 4 == MAX_HEADER_BYTES
    assert (await parse(part(header, "x") + "--b--\r\n")).error is None
    assert (await parse(part(header + "p", "x") + "--b--\r\n")).error is MultipartError.LIMIT
    # 文本字段合计（名称 + 值 + 2）超过 2 MiB
    value = "v" * (MAX_POST_SIZE // 2 - 3)
    two = part(field, value) * 2
    assert (await parse(two + "--b--\r\n")).error is None
    assert (await parse(two + part(field, "") + "--b--\r\n")).error is MultipartError.LIMIT


@pytest.mark.parametrize(
    "body",
    [
        "--b\r\nContent-Disposition: form-data; name=f\r\nSECRET\r\n\r\nx\r\n--b--\r\n",
        "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nSECRET",
        "preamble only",
        "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n--bX",
    ],
)
async def test_malformed(body: str) -> None:
    assert (await parse(body)).error is MultipartError.MALFORMED


async def test_files_are_removed_on_failure() -> None:
    body = part('Content-Disposition: form-data; name="file"; filename="a.txt"', "abc") + "--b"
    before = set(os.listdir(_temp_dir()))
    form = await parse(body)
    assert (form.error, form.files) == (MultipartError.MALFORMED, [])
    assert {name for name in set(os.listdir(_temp_dir())) - before if name.startswith("yudao-multipart-")} == set()


def _exists(path: str) -> bool:
    return os.path.exists(path)


def _temp_dir() -> str:
    import tempfile

    return tempfile.gettempdir()


def build_app(seen: list[str] | None = None) -> FastAPI:
    app = FastAPI(redirect_slashes=False)
    routes = RouteGroup()

    @routes.route("POST", "/system/form", require_permission("demo:query"))
    async def form_endpoint(request: Request) -> Response:
        scope = await tenant_scope(request)
        params = await Params.of(request)
        form = multipart_form(request.scope)
        files = [] if form is None else [(item.field, item.filename, item.size) for item in form.files]
        if seen is not None and form is not None:
            seen.extend(item.path for item in form.files)
            assert all(_exists(item.path) for item in form.files)
        return success({"tenant": scope.tenant_id, "f": params.first("f"), "files": files})

    @routes.route("GET", "/system/ignore", PERMIT_ALL)
    async def ignore_endpoint(request: Request) -> Response:
        return success(True)

    app.include_router(routes.router)
    app.state.route_group = routes
    app.state.security_backend = FakeBackend()
    install_exception_handlers(app)
    app.add_middleware(SystemExceptionMiddleware)
    app.add_middleware(MultipartMiddleware)
    return app


@pytest.fixture
async def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=build_app()), base_url="http://testserver")


MULTIPART = {"Content-Type": "multipart/form-data; boundary=b"}
VALID = (
    "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n"
    '--b\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n\r\nabc\r\n--b--\r\n'
)
OVER_LIMIT = "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx\r\n" * (MAX_PARTS + 1) + "--b--\r\n"
MALFORMED = "--b\r\nContent-Disposition: form-data; name=f\r\n\r\nx"
TOO_LARGE = result(400, "上传文件过大，请调整后重试")


@pytest.mark.parametrize(
    ("method", "path", "headers", "body", "expected"),
    [
        ("POST", "/admin-api/system/form", auth("admin-t1"), OVER_LIMIT, TOO_LARGE),
        ("POST", "/admin-api/system/form", auth("admin-t1"), MALFORMED, result(500, "系统异常")),
        ("POST", "/admin-api/system/form", {}, OVER_LIMIT, result(401, "账号未登录")),
        ("POST", "/admin-api/system/form", auth("admin-t1", 2), OVER_LIMIT, result(403, "您无权访问该租户的数据")),
        ("GET", "/admin-api/system/ignore", {"tenant-id": "1"}, OVER_LIMIT, TOO_LARGE),
        ("POST", "/admin-api/system/none", auth("admin-t1"), OVER_LIMIT, TOO_LARGE),
        ("DELETE", "/admin-api/system/form", auth("admin-t1"), OVER_LIMIT, TOO_LARGE),
        ("POST", "/admin-api/system/form", auth("plain-t1", 1, **{"visit-tenant-id": "2"}), OVER_LIMIT, TOO_LARGE),
        (
            "POST",
            "/admin-api/system/form",
            auth("admin-t1"),
            VALID,
            result(0, "", {"tenant": 1, "f": "x", "files": [["file", "a.txt", 3]]}),
        ),
        (
            "POST",
            "/admin-api/system/none",
            auth("admin-t1"),
            VALID,
            result(404, "请求地址不存在:admin-api/system/none"),
        ),
    ],
)
async def test_failure_order(
    client: httpx.AsyncClient, method: str, path: str, headers: dict[str, str], body: str, expected: object
) -> None:
    """DispatcherServlet#checkMultipart：解析失败在过滤器（401、租户守卫）之后、查找处理器（405、404）与切换租户校验之前
    报错；超限 400，格式错误按系统异常；合法请求不变。"""
    response = await client.request(method, path, headers={**MULTIPART, **headers}, content=body.encode())
    assert (response.status_code, response.json()) == (200, expected)


async def test_token_from_multipart_field(client: httpx.AsyncClient) -> None:
    """表单部件里的 token 与 urlencoded 表单一样是 Servlet 参数。"""
    body = '--b\r\nContent-Disposition: form-data; name="token"\r\n\r\nadmin-t1\r\n--b--\r\n'
    response = await client.post("/admin-api/system/form", headers={**MULTIPART, "tenant-id": "1"}, content=body)
    assert response.json() == result(0, "", {"tenant": 1, "f": None, "files": []})


async def test_failure_logs_no_request_data(client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture) -> None:
    secret = "SECRET-TOKEN-VALUE"
    bodies = [
        "--b\r\nContent-Disposition: form-data; name=f\r\n" + secret + "\r\n\r\nx\r\n--b--\r\n",
        "--b\r\nContent-Disposition: form-data; name=f\r\n\r\n" + secret,
        '--b\r\nContent-Disposition: form-data; name="' + secret + '"; ' + secret + "\r\n\r\nx\r\n--b--\r\n",
    ]
    with caplog.at_level(logging.INFO):
        for body in bodies:
            response = await client.post(
                "/admin-api/system/form", headers={**MULTIPART, **auth("admin-t1")}, content=body
            )
            assert response.json() == result(500, "系统异常")
    text = "\n".join(record.getMessage() + str(record.exc_info) for record in caplog.records)
    assert secret not in text
    assert "multipart" in text


async def test_middleware_removes_files_after_request() -> None:
    seen: list[str] = []
    transport = httpx.ASGITransport(app=build_app(seen))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as local:
        response = await local.post("/admin-api/system/form", headers={**MULTIPART, **auth("admin-t1")}, content=VALID)
    assert response.json()["code"] == 0
    assert seen and not any(_exists(path) for path in seen)
