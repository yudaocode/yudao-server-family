"""framework.apilog 与 web 接入的单测（不连库，写入用内存 ApiLogWriter）。

`fixtures/apilog_jackson_probe.tsv` 是 Go 参照在 JDK 17 + Jackson 2.21.4 上按 ApiAccessLogFilter#sanitizeJson、
GlobalExceptionHandler#buildExceptionLog、StrUtils#maxLength 的写法实跑的结果（`output/go/apilog-probe/result.log`
原样复制，每行：模式、base64 输入、额外脱敏键或截断长度、base64 期望值或 NULL）。
"""

from __future__ import annotations

import base64
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from starlette.requests import Request
from starlette.responses import Response

from app.config import load_config
from app.framework import redis as redis_support
from app.framework.apilog.dispatcher import AccessLog, ApiLogDispatcher, ErrorLog, bound_bytes, bound_chars
from app.framework.apilog.exception import exception_columns
from app.framework.apilog.json_sanitize import double_text, sanitize_json
from app.framework.apilog.params import (
    ParamMap,
    access_request_params,
    error_request_params,
    is_sanitized_param,
    max_length,
    sanitize_keys,
)
from app.framework.apilog.routes import family_sanitize_keys, lookup_route, operate_type_of, route_key
from app.framework.common.exception import ServiceException
from app.framework.config import JsonFormatter
from app.framework.db import Database
from app.framework.security import AUTHENTICATED, PERMIT_ALL, require_permission
from app.framework.web.apilog import ApiLogConfig
from app.framework.web.apilog_middleware import ApiLogMiddleware
from app.framework.web.cors import CorsMiddleware
from app.framework.web.errors import SystemExceptionMiddleware, install_exception_handlers
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import tenant_scope
from app.infra.config.schemas import ConfigSaveReqVO
from app.lifecycle import Resources
from app.main import create_app
from tests.framework.test_web_routes import FakeBackend

PROBE = Path(__file__).parent / "fixtures" / "apilog_jackson_probe.tsv"


def probe_rows(mode: str) -> list[tuple[bytes, str, str | None]]:
    rows = []
    for line in PROBE.read_text(encoding="utf-8").splitlines():
        row_mode, data, extra, result = line.split("\t")
        if row_mode == mode:
            want = None if result == "NULL" else base64.b64decode(result).decode("utf-8")
            rows.append((base64.b64decode(data), extra, want))
    return rows


def extra_keys(extra: str) -> list[str]:
    return [] if extra in ("", "-") else extra.split(",")


# JDK 17 Double.toString 对 1e23 输出 9.999999999999999E22（不是最短表示），Python 与 Go 参照都输出 1.0E23
KNOWN_DOUBLE_DIFFERENCE = b'{"n":1e23}'


def test_sanitize_json_matches_jackson_probe() -> None:
    rows = probe_rows("json")
    assert len(rows) == 80
    for body, extra, want in rows:
        if body == KNOWN_DOUBLE_DIFFERENCE:
            assert sanitize_json(body, sanitize_keys([])) == '{"n":1.0E23}'
            continue
        assert sanitize_json(body, sanitize_keys(extra_keys(extra))) == want, body


@pytest.mark.parametrize("mode", ["access", "error"])
def test_request_params_match_java_probe(mode: str) -> None:
    rows = probe_rows(mode)
    assert len(rows) == 18
    build = access_request_params if mode == "access" else error_request_params
    for data, extra, want in rows:
        params_text, has_body, body_text = data.decode("utf-8").partition("\x00")
        params: dict[str, list[str]] = {}
        for name, value in json.loads(params_text):
            params.setdefault(name, []).append(value)
        body = body_text.encode("utf-8") if has_body else None
        assert build(ParamMap(params), body, extra_keys(extra)) == want, data


def test_sanitize_matches_bracket_param_names() -> None:
    # 与业务读取一致：Params.all 在 name 缺失时回退 name[]，敏感键加 [] 一并删除（Java 只删完全同名的键）
    keys = sanitize_keys([])
    assert is_sanitized_param("refreshToken[]", keys) and is_sanitized_param("password", keys)
    assert not is_sanitized_param("password[0]", keys) and not is_sanitized_param("name[]", keys)
    params = ParamMap({"refreshToken[]": ["PLACEHOLDER-TOKEN"], "name[]": ["n"]})
    assert params.to_json(keys) == '{"name[]":"n"}'


def test_max_length_matches_java_probe() -> None:
    rows = probe_rows("trunc")
    assert len(rows) == 9
    for data, limit, want in rows:
        assert max_length(data.decode("utf-8"), int(limit)) == want


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (1.0, "1.0"),
        (100.0, "100.0"),
        (0.1, "0.1"),
        (0.001, "0.001"),
        (0.0001, "1.0E-4"),
        (1e7, "1.0E7"),
        (9999999.0, "9999999.0"),
        (12345678.9, "1.23456789E7"),
        (-0.0, "-0.0"),
        (5e-324, "4.9E-324"),
        (1.7976931348623157e308, "1.7976931348623157E308"),
        (float("inf"), "Infinity"),
    ],
)
def test_double_text(value: float, text: str) -> None:
    assert double_text(value) == text


def test_sanitize_json_depth_limit() -> None:
    assert sanitize_json(b"[" * 1000 + b"]" * 1000, sanitize_keys([])) == "[" * 1000 + "]" * 1000
    assert sanitize_json(b"[" * 1001 + b"]" * 1001, sanitize_keys([])) is None


def test_bounded_columns_follow_mysql_strict_rules() -> None:
    assert bound_chars("1" * 50, 50) == "1" * 50
    # 超出部分只有空白：MySQL 截掉并告警，这里直接留前 width 个
    assert bound_chars("1" * 50 + " \t\n", 50) == "1" * 50
    # 超出部分有其它字符：留前 width 个加第一个非空白字符，仍然超宽被拒
    assert bound_chars("1" * 50 + " \t2xyz", 50) == "1" * 50 + "2"
    # 跨过字节上限的多字节字符本身不是空白，留下后仍然超长
    assert bound_bytes("中" * 3, 7) == "中中中"
    assert bound_bytes("a" * 5 + "  ", 5) == "a" * 5
    log = AccessLog(
        user_id=0,
        user_type=0,
        request_method="GET",
        request_url="/x",
        request_params="p" * 9000,
        user_ip="1" * 60,
        user_agent="ua",
        operate_module=None,
        operate_name=None,
        operate_type=None,
        begin_time=datetime.now(UTC),
        end_time=datetime.now(UTC),
        duration=0,
        result_code=0,
        result_msg="m" * 600,
        tenant_id=0,
    ).bounded()
    assert log.request_params is not None
    assert (len(log.request_params), log.request_params[-3:]) == (8000, "...")
    assert (len(log.result_msg), len(log.user_ip)) == (512, 51)


def test_routes_metadata() -> None:
    route = lookup_route("GET", "/admin-api/system/auth/get-permission-info")
    assert route is not None
    assert (route.module, route.name, operate_type_of(route, "GET"), operate_type_of(route, "HEAD")) == (
        "管理后台 - 认证",
        "获取登录用户的权限信息",
        1,
        0,
    )
    assert lookup_route("HEAD", "/admin-api/system/auth/get-permission-info") == route
    config = lookup_route("POST", "/admin-api/infra/config/create")
    assert config is not None and config.sanitize_keys == ("value",)
    # 结尾的 `{名字:path}` 对应 Spring 的 `**`；不带结尾段的 `/get` 是同一个 Java 映射
    download = lookup_route("GET", "/admin-api/infra/file/{configId}/get/{path:path}")
    assert download is not None and (download.module, download.name) == ("管理后台 - 文件存储", "下载文件")
    assert lookup_route("HEAD", "/admin-api/infra/file/{configId}/get") == download
    assert route_key("GET", "/admin-api/infra/file/{configId}/get") == "GET /admin-api/infra/file/{configId}/get/**"
    upload = lookup_route("POST", "/admin-api/infra/file/create")
    assert upload is not None and upload.sanitize_keys[-1:] == ("url",)
    # 没有匹配到路由：按规整后的路径取有意多删的键，不看方法
    assert family_sanitize_keys("PUT", None, "/admin-api/infra/config/create/") == ("value",)
    assert family_sanitize_keys("GET", None, "/app-api/infra/file/create") == ("url",)
    assert family_sanitize_keys("PUT", "/admin-api/infra/config/create", "") == ()


def test_every_registered_route_has_java_metadata() -> None:
    config = load_config(
        {"YUDAO_DATABASE_URL": "mysql://u:p@127.0.0.1:1/db", "YUDAO_REDIS_URL": "redis://127.0.0.1:1/0"}
    )
    resources = Resources(
        Database.connect_mysql(config.database_url, config.time_zone, 1), redis_support.connect(config.redis_url)
    )
    app = create_app(config, resources)
    # app.routes 里是整个挂载的路由组，不展开成单条路由
    routes = [
        (method, route.path)
        for route in app.state.route_group.router.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    ]
    assert ("GET", "/admin-api/infra/config/page") in routes
    assert [route for route in routes if lookup_route(*route) is None] == []


def raise_nested() -> None:
    try:
        raise KeyError("inner")
    except KeyError as error:
        raise RuntimeError("outer") from error


def test_exception_columns() -> None:
    try:
        raise_nested()
    except RuntimeError as error:
        columns = exception_columns(error)
    # 单引号里的字面量按安全投影屏蔽（KeyError 的文本是 repr）
    assert (columns.name, columns.message, columns.root_cause_message) == (
        "builtins.RuntimeError",
        "RuntimeError: outer",
        "KeyError: '***'",
    )
    assert (columns.class_name, columns.method_name, columns.file_name) == (
        "tests.framework.test_apilog",
        "raise_nested",
        "test_apilog.py",
    )
    assert columns.line_number > 0
    assert columns.stack_trace.startswith(
        "builtins.RuntimeError: outer\n\tat tests.framework.test_apilog.raise_nested("
    )


class MemoryWriter:
    def __init__(self) -> None:
        self.access: list[AccessLog] = []
        self.errors: list[ErrorLog] = []

    async def create_api_access_log(self, log: AccessLog) -> None:
        self.access.append(log)

    async def create_api_error_log(self, log: ErrorLog) -> None:
        self.errors.append(log)


def build_app(writer: MemoryWriter, access_log_enable: bool = True) -> FastAPI:
    app = FastAPI(redirect_slashes=False)
    routes = RouteGroup()

    @routes.route("GET", "/system/auth/get-permission-info", AUTHENTICATED)
    async def permission_info(request: Request) -> Response:
        return success((await Params.of(request)).string("x"))

    @routes.route("POST", "/infra/config/create", require_permission("demo:query"))
    async def create_config(request: Request) -> Response:
        req = await bind_json(request, ConfigSaveReqVO)
        await tenant_scope(request)
        raise ServiceException(1_001_000_002, "参数配置 key " + (req.key or ""))

    @routes.route("POST", "/system/auth/logout", PERMIT_ALL)
    async def logout(request: Request) -> Response:
        return success((await Params.of(request)).string("a"))

    @routes.route("DELETE", "/infra/config/delete-list", AUTHENTICATED)
    async def delete_list(request: Request) -> Response:
        raise RuntimeError("boom")

    app.include_router(routes.router)
    app.state.route_group = routes
    app.state.security_backend = FakeBackend()
    install_exception_handlers(app)
    dispatcher = ApiLogDispatcher(writer)
    app.state.api_log_dispatcher = dispatcher
    app.add_middleware(SystemExceptionMiddleware)
    app.add_middleware(ApiLogMiddleware, config=ApiLogConfig(dispatcher, access_log_enable))
    app.add_middleware(CorsMiddleware)
    return app


def client_of(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


ADMIN = {"Authorization": "Bearer admin-t1", "tenant-id": "1"}


async def test_access_log_result_and_handler_metadata() -> None:
    writer = MemoryWriter()
    app = build_app(writer)
    async with client_of(app) as client:
        ok = await client.get("/admin-api/system/auth/get-permission-info?x=1&x=2&token=t", headers=ADMIN)
        assert ok.json()["data"] == "1,2"
        # 匿名：过滤器直接写出 401，结果码 0、提示为空、没有处理器信息
        anonymous = await client.get("/admin-api/system/auth/get-permission-info", headers={"tenant-id": "7"})
        assert anonymous.json()["code"] == 401
        head = await client.head("/admin-api/system/auth/get-permission-info", headers=ADMIN)
        assert head.status_code == 200
        await app.state.api_log_dispatcher.drain()
    first, second, third = writer.access
    assert (first.request_params, first.result_code, first.result_msg) == (
        '{"query":"{\\"x\\":\\"1,2\\"}","body":null}',
        0,
        "",
    )
    assert (first.operate_module, first.operate_name, first.operate_type) == (
        "管理后台 - 认证",
        "获取登录用户的权限信息",
        1,
    )
    assert (first.user_id, first.user_type, first.tenant_id, first.request_url) == (
        1,
        2,
        1,
        "/admin-api/system/auth/get-permission-info",
    )
    assert (second.user_id, second.user_type, second.tenant_id, second.result_code, second.result_msg) == (
        0,
        2,
        7,
        0,
        "",
    )
    assert (second.operate_module, second.operate_type, second.request_params) == (
        None,
        None,
        '{"query":null,"body":null}',
    )
    assert (third.request_method, third.operate_module, third.operate_type) == ("HEAD", "管理后台 - 认证", 0)
    assert writer.errors == []


async def test_json_body_sanitized_and_service_error_code() -> None:
    writer = MemoryWriter()
    app = build_app(writer)
    body = {"category": "c", "name": "n", "key": "k", "value": "secret-value", "visible": False, "password": "p"}
    async with client_of(app) as client:
        response = await client.post("/admin-api/infra/config/create", json=body, headers=ADMIN)
        assert response.json() == {"code": 1_001_000_002, "data": None, "msg": "参数配置 key k"}
        # 405 没有处理器：按路径多删 value，结果码照记
        put = await client.put("/admin-api/infra/config/create", json=body, headers=ADMIN)
        assert put.json()["code"] == 405
        missing = await client.get("/admin-api/infra/none", headers=ADMIN)
        assert missing.json()["code"] == 404
        await app.state.api_log_dispatcher.drain()
    create, put_log, missing_log = writer.access
    params = json.loads(create.request_params or "")
    assert json.loads(params["body"]) == {"category": "c", "name": "n", "key": "k", "visible": False}
    assert (create.result_code, create.result_msg, create.operate_type) == (1_001_000_002, "参数配置 key k", 2)
    assert "secret-value" not in (put_log.request_params or "")
    assert (put_log.result_code, put_log.operate_module, put_log.operate_type) == (405, None, None)
    assert (missing_log.result_code, missing_log.result_msg) == (404, "请求地址不存在:admin-api/infra/none")


async def test_form_params_and_body_replay() -> None:
    writer = MemoryWriter()
    app = build_app(writer)
    async with client_of(app) as client:
        response = await client.post(
            "/admin-api/system/auth/logout?q=1", data={"a": "x", "password": "p"}, headers={"tenant-id": "1"}
        )
        assert response.json()["data"] == "x"
        await app.state.api_log_dispatcher.drain()
    (log,) = writer.access
    # q、a 落在 HashMap 的同一个桶（97 & 15 == 113 & 15），按 Tomcat 参数表的顺序：查询串在前
    assert log.request_params == '{"query":"{\\"q\\":\\"1\\",\\"a\\":\\"x\\"}","body":null}'


async def test_system_error_writes_error_log_and_visit_tenant() -> None:
    writer = MemoryWriter()
    app = build_app(writer)
    async with client_of(app) as client:
        response = await client.delete(
            "/admin-api/infra/config/delete-list?ids=&password=p", headers={**ADMIN, "visit-tenant-id": "2"}
        )
        assert response.json() == {"code": 500, "data": None, "msg": "系统异常"}
        await app.state.api_log_dispatcher.drain()
    (error,) = writer.errors
    assert (error.request_params, error.exception_name, error.exception_message) == (
        '{"query":{"ids":""},"body":null}',
        "builtins.RuntimeError",
        "RuntimeError: boom",
    )
    assert (error.exception_method_name, error.exception_file_name, error.operator) == (
        "delete_list",
        "test_apilog.py",
        1,
    )
    # 错误日志记访问的租户；访问日志在换回用户租户之后写入
    (access,) = writer.access
    assert (error.tenant_id, access.tenant_id) == (2, 1)
    assert (access.result_code, access.result_msg, access.operate_type, access.operate_name) == (
        500,
        "系统异常",
        4,
        "批量删除参数配置",
    )


async def test_access_log_disabled_keeps_error_log() -> None:
    writer = MemoryWriter()
    app = build_app(writer, access_log_enable=False)
    async with client_of(app) as client:
        await client.get("/admin-api/system/auth/get-permission-info", headers=ADMIN)
        await client.delete("/admin-api/infra/config/delete-list?ids=1", headers=ADMIN)
        await app.state.api_log_dispatcher.drain()
    assert (len(writer.access), len(writer.errors)) == (0, 1)


MIDDLEWARE_LOGGER = "app.framework.web.apilog_middleware"


async def _assert_log_failure_isolated(caplog: pytest.LogCaptureFixture) -> None:
    """业务响应与「系统异常」响应照常返回，日志一条都没写；失败只记应用日志，经同一安全投影屏蔽合成占位值。"""
    caplog.set_level(logging.ERROR, logger=MIDDLEWARE_LOGGER)
    writer = MemoryWriter()
    app = build_app(writer)
    async with client_of(app) as client:
        ok = await client.get("/admin-api/system/auth/get-permission-info?x=1", headers=ADMIN)
        assert ok.json() == {"code": 0, "data": "1", "msg": ""}
        failed = await client.delete("/admin-api/infra/config/delete-list?ids=1", headers=ADMIN)
        assert failed.json() == {"code": 500, "data": None, "msg": "系统异常"}
        await app.state.api_log_dispatcher.drain()
    assert (writer.access, writer.errors) == ([], [])
    records = [record for record in caplog.records if record.name == MIDDLEWARE_LOGGER]
    assert sorted(record.getMessage() for record in records) == [
        "组装 API 访问日志失败",
        "组装 API 访问日志失败",
        "组装 API 错误日志失败",
    ]
    for record in records:
        line = JsonFormatter().format(record)
        assert "PLACEHOLDER-PW" not in line
        assert "builtins.RuntimeError: " in json.loads(line)["error"]
        assert " password=***\n\tat " in json.loads(line)["error"]


async def test_log_assembly_failure_keeps_business_response(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app.framework.web import apilog_middleware

    def broken(*args: object) -> None:
        raise RuntimeError("assembly password=PLACEHOLDER-PW")

    monkeypatch.setattr(apilog_middleware, "access_request_params", broken)
    monkeypatch.setattr(apilog_middleware, "exception_columns", broken)
    await _assert_log_failure_isolated(caplog)


async def test_log_enqueue_failure_keeps_business_response(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(self: ApiLogDispatcher, log: object) -> None:
        raise RuntimeError("enqueue password=PLACEHOLDER-PW")

    monkeypatch.setattr(ApiLogDispatcher, "submit_access", broken)
    monkeypatch.setattr(ApiLogDispatcher, "submit_error", broken)
    await _assert_log_failure_isolated(caplog)
