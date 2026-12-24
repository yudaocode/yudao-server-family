from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi import FastAPI
from starlette.types import Message, Receive, Scope, Send

from app.framework.apilog.dispatcher import ApiLogDispatcher
from app.framework.web.apilog import ApiLogConfig
from app.framework.web.apilog_middleware import ApiLogMiddleware
from app.framework.web.cors import CorsMiddleware
from app.framework.web.firewall import ConnectorMiddleware, HttpFirewallMiddleware, rejects_target
from tests.framework.test_apilog import ADMIN, MemoryWriter, client_of

UNAUTHORIZED = b'{"code":401,"data":null,"msg":"\xe8\xb4\xa6\xe5\x8f\xb7\xe6\x9c\xaa\xe7\x99\xbb\xe5\xbd\x95"}'


@pytest.mark.parametrize(
    "path",
    [
        b"/admin-api/infra/file/1/get/a/./x.png",
        b"/admin-api/infra/file/1/get/..%2Fx.png",
        b"/admin-api/infra/file/1/get/a/../x.png",
        b"/admin-api//system/user/page",
        b"/admin-api/system/user/.",
        b"/admin-api/system/user/..",
        b"/admin-api/system/user;jsessionid=1",
        b"/a%2e%2e/b",
        b"/a%2E/b",
        b"/a%25/b",
        b"/a%5Cb",
        b"/a\\b",
        b"/a%00b",
        b"/a%0Ab",
        b"/a%0db",
        b"/a\x7fb",
        "/中".encode(),
    ],
)
def test_rejected_paths(path: bytes) -> None:
    assert rejects_target(path, b"")


@pytest.mark.parametrize(
    "path",
    [
        b"/",
        b"/admin-api/system/user/page",
        b"/admin-api/infra/file/1/get/a.b/x..png",
        b"/admin-api/infra/file/1/get/%E4%B8%AD.png",
        b"/admin-api/infra/file/1/get/a+b%20c.png",
        b"/admin-api/system/user/page/",
    ],
)
def test_accepted_paths(path: bytes) -> None:
    assert not rejects_target(path, b"")


async def _call(raw_path: bytes, query: bytes = b"", method: str = "GET") -> tuple[int, str, bytes]:
    """返回状态、处理到哪一段（connector、firewall、app）与响应体。"""
    reached = ["connector"]

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        reached.append("app")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {"type": "http", "method": method, "path": "/", "raw_path": raw_path, "query_string": query}
    firewall = HttpFirewallMiddleware(inner)

    async def outer(scope: Scope, receive: Receive, send: Send) -> None:
        reached.append("firewall")
        await firewall(scope, receive, send)

    await ConnectorMiddleware(outer)(scope, receive, send)
    return sent[0]["status"], reached[-1], b"".join(message.get("body", b"") for message in sent[1:])


def test_rejecting_stage() -> None:
    assert asyncio.run(_call(b"/a/x/./y")) == (400, "firewall", UNAUTHORIZED)
    assert asyncio.run(_call(b"/a/x%80")) == (400, "connector", b"")
    # 先查方法，响应体为空
    assert asyncio.run(_call(b"/a/x/./y", method="PROPFIND")) == (400, "firewall", b"")
    # 查询串只检查未编码的字符
    assert asyncio.run(_call(b"/a/x", b"p=../%2e;")) == (200, "app", b"ok")
    assert asyncio.run(_call(b"/a/x", b"createTime[0]=1")) == (400, "connector", b"")
    assert asyncio.run(_call(b"/a/x", b"createTime%5B0%5D=1")) == (200, "app", b"ok")


def test_matches_java_probe() -> None:
    """`fixtures/http_firewall_probe.tsv` 是 `fixtures/FirewallProbe.java` 在 JDK 17.0.17 上用固定 Java 9be291b8 的依赖
    （Tomcat 10.1.55、Spring Security 6.5.11 的默认防火墙）逐个发送原始请求得到的结果：类别，路径、查询串或方法的十六
    进制，状态，响应体长度，由谁回应（connector 表示没有进入过滤器链）。路径覆盖每个字节的编码写法与原始写法，查询串覆
    盖每个字节的原始写法。连接器拒绝时 Java 带 HTML 错误页，不比较响应体。"""
    text = (Path(__file__).parent / "fixtures" / "http_firewall_probe.tsv").read_text(encoding="utf-8")
    rows = [line.split("\t") for line in text.splitlines()]
    assert [sum(row[0] == kind for row in rows) for kind in ("path", "query", "method")] == [847, 242, 16]

    async def run() -> list[tuple[bytes, tuple[int, str, bool], tuple[int, str, bool]]]:
        different = []
        for kind, code, status, size, stage in rows:
            value = bytes.fromhex(code)
            if kind == "path":
                got = await _call(value)
            elif kind == "query":
                got = await _call(b"/p/ab", value)
            else:
                got = await _call(b"/p/ab", method=value.decode())
            connector = stage == "connector"
            expected = (int(status), "connector" if connector else "outer", not connector and size != "0")
            # HEAD 的响应体由 Uvicorn 去掉
            has_body = bool(got[2]) and value != b"HEAD"
            actual = (got[0], "connector" if got[1] == "connector" else "outer", has_body)
            if actual != expected:
                different.append((value, expected, actual))
        return different

    assert asyncio.run(run()) == []


async def test_response_headers_and_access_log() -> None:
    """Java 9be291b8 完整服务的实跑：连接器拒绝的没有跨域响应头，TRACE 带 Allow；防火墙拒绝的有跨域响应头，预检请求在
    防火墙之前返回。访问日志没有实跑，按 ApiAccessLogFilter 的源码与位置：防火墙拒绝的各一条，还没有认证，结果码 0。"""
    writer = MemoryWriter()
    dispatcher = ApiLogDispatcher(writer)
    app = FastAPI(redirect_slashes=False)
    app.add_middleware(HttpFirewallMiddleware)
    app.add_middleware(ApiLogMiddleware, config=ApiLogConfig(dispatcher, True))
    app.add_middleware(CorsMiddleware)
    app.add_middleware(ConnectorMiddleware)
    headers = {**ADMIN, "Origin": "http://localhost:3000"}
    async with client_of(app) as client:
        refused = await client.get("/admin-api/system;a=b/user/page", headers=headers)
        assert (refused.status_code, refused.content) == (400, UNAUTHORIZED)
        assert refused.headers["content-type"] == "application/json"
        assert refused.headers["access-control-allow-origin"] == "http://localhost:3000"
        unknown = await client.request("PROPFIND", "/admin-api/system/user/page", headers=headers)
        assert (unknown.status_code, unknown.content) == (400, b"")
        assert unknown.headers["access-control-allow-credentials"] == "true"
        preflight = await client.options(
            "/admin-api/system;a=b/user/page", headers={**headers, "Access-Control-Request-Method": "GET"}
        )
        assert preflight.status_code == 200
        for method, path in (("GET", "/admin-api/system/user/page%80"), ("TRACE", "/admin-api/system/user/page")):
            response = await client.request(method, path, headers=headers)
            assert (response.status_code, response.content) == (400, b"")
            assert not [name for name in response.headers if name == "vary" or name.startswith("access-control-")]
            allow = "HEAD, DELETE, POST, GET, OPTIONS, PUT" if method == "TRACE" else None
            assert response.headers.get("allow") == allow
        await dispatcher.drain()
    assert [
        (row.request_method, row.request_url, row.user_id, row.tenant_id, row.result_code) for row in writer.access
    ] == [
        ("GET", "/admin-api/system;a=b/user/page", 0, 1, 0),
        ("PROPFIND", "/admin-api/system/user/page", 0, 1, 0),
    ]
