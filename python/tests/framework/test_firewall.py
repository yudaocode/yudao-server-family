from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from starlette.types import Message, Receive, Scope, Send

from app.framework.web.firewall import HttpFirewallMiddleware, rejects_path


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
    assert rejects_path(path)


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
    assert not rejects_path(path)


async def _call(raw_path: bytes, query: bytes = b"", method: str = "GET") -> tuple[int, bytes]:
    reached: list[bool] = []

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        reached.append(True)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {"type": "http", "method": method, "path": "/", "raw_path": raw_path, "query_string": query}
    await HttpFirewallMiddleware(inner)(scope, receive, send)
    assert bool(reached) == (sent[0]["status"] == 200)
    return sent[0]["status"], b"".join(message.get("body", b"") for message in sent[1:])


def test_middleware_returns_empty_400_before_routing() -> None:
    assert asyncio.run(_call(b"/a/x/./y")) == (400, b"")
    # 查询串只检查未编码的字符
    assert asyncio.run(_call(b"/a/x", b"p=../%2e;")) == (200, b"ok")
    assert asyncio.run(_call(b"/a/x", b"createTime[0]=1")) == (400, b"")
    assert asyncio.run(_call(b"/a/x", b"createTime%5B0%5D=1")) == (200, b"ok")


def test_matches_java_probe() -> None:
    """`fixtures/http_firewall_probe.tsv` 是 `fixtures/FirewallProbe.java` 在 JDK 17.0.17 上用固定 Java 9be291b8 的依赖
    （Tomcat 10.1.55、Spring Security 6.5.11 的默认防火墙）逐个发送原始请求得到的 HTTP 状态：类别，路径、查询串或方
    法的十六进制，状态，200 表示放行。路径覆盖每个字节的编码写法与原始写法，查询串覆盖每个字节的原始写法。"""
    text = (Path(__file__).parent / "fixtures" / "http_firewall_probe.tsv").read_text(encoding="utf-8")
    rows = [
        (kind, bytes.fromhex(value), int(status))
        for kind, value, status in (line.split("\t") for line in text.splitlines())
    ]
    assert [sum(row[0] == kind for row in rows) for kind in ("path", "query", "method")] == [718, 241, 16]

    async def run() -> list[tuple[bytes, int, int]]:
        different = []
        for kind, value, status in rows:
            if kind == "path":
                got, _ = await _call(value)
            elif kind == "query":
                got, _ = await _call(b"/p/ab", value)
            else:
                got, _ = await _call(b"/p/ab", method=value.decode())
            if got != status:
                different.append((value, status, got))
        return different

    assert asyncio.run(run()) == []
