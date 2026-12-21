from __future__ import annotations

import asyncio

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


async def _call(raw_path: bytes, query: bytes = b"") -> tuple[int, bytes]:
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

    scope: Scope = {"type": "http", "method": "GET", "path": "/", "raw_path": raw_path, "query_string": query}
    await HttpFirewallMiddleware(inner)(scope, receive, send)
    assert bool(reached) == (sent[0]["status"] == 200)
    return sent[0]["status"], b"".join(message.get("body", b"") for message in sent[1:])


def test_middleware_returns_empty_400_before_routing() -> None:
    assert asyncio.run(_call(b"/a/x/./y")) == (400, b"")
    # 查询串不检查
    assert asyncio.run(_call(b"/a/x", b"p=../%2e;")) == (200, b"ok")
