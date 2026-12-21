"""read_body 的 32 MiB 上限：声明长度超限时先读完上限加 1 字节再拒绝（同 Go 的 LimitReader），客户端不会在上传途中
被断开（公共 E2E test_request_limits.test_json_body_over_limit）；恰好上限照常读取。"""

from __future__ import annotations

import pytest
from starlette.requests import Request
from starlette.types import Message

from app.framework.common.exception import ServiceException
from app.framework.web.body import MAX_BODY_BYTES
from app.framework.web.request import read_body

CHUNK = 1 << 20


def _request(total: int, declared: int | None) -> tuple[Request, list[int]]:
    """请求体按 1 MiB 分块送出；返回请求与已送出的字节数（单元素列表）。"""
    sent = [0]

    async def receive() -> Message:
        size = min(CHUNK, total - sent[0])
        sent[0] += size
        return {"type": "http.request", "body": b"a" * size, "more_body": sent[0] < total}

    headers = [(b"content-type", b"application/json")]
    if declared is not None:
        headers.append((b"content-length", str(declared).encode()))
    scope = {"type": "http", "method": "POST", "path": "/", "headers": headers, "query_string": b""}
    return Request(scope, receive), sent


async def test_declared_over_limit_reads_limit_plus_one_then_rejects() -> None:
    total = MAX_BODY_BYTES + 1
    request, sent = _request(total, total)
    with pytest.raises(ServiceException) as error:
        await read_body(request)
    assert (error.value.code, error.value.msg) == (400, "请求体过大，请调整后重试")
    assert sent[0] == total


async def test_declared_far_over_limit_stops_after_limit() -> None:
    request, sent = _request(MAX_BODY_BYTES + 5 * CHUNK, MAX_BODY_BYTES + 5 * CHUNK)
    with pytest.raises(ServiceException):
        await read_body(request)
    assert MAX_BODY_BYTES < sent[0] <= MAX_BODY_BYTES + CHUNK


async def test_chunked_over_limit_rejects_and_exact_limit_is_read() -> None:
    request, _ = _request(MAX_BODY_BYTES + 1, None)
    with pytest.raises(ServiceException):
        await read_body(request)
    request, _ = _request(MAX_BODY_BYTES, MAX_BODY_BYTES)
    assert len(await read_body(request)) == MAX_BODY_BYTES
