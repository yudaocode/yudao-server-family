"""进入过滤器链之前拒绝的请求方法与地址，返回空响应体，除 CONNECT 外都是 HTTP 400：

- Tomcat 10.1 连接器：路径里的编码斜杠 `%2F`（encodedSolidusHandling 默认 reject）与编码反斜杠 `%5C`，不完整的百分号
  编码，解码后不是 UTF-8；路径与查询串里原样写出的 `"`、`<`、`[`、`{` 等字符与反斜杠；方法 CONNECT（501）；
- Spring Security 6 默认的 StrictHttpFirewall：原始请求 URI 不是规范路径（`//`、`/./`、`/../`、以 `/.` 或 `/..`
  结尾），含分号、编码的句点或百分号、反斜杠、空字符、换行、回车与 U+2028、U+2029（含编码写法），或有 ASCII 可打印
  字符以外的字节；GET、POST 等七种以外的方法。

固定 Java 依赖的实跑样本是 tests/framework/fixtures/http_firewall_probe.tsv（只比较状态，没有比较响应体）。

Java 9be291b8 实跑：`/admin-api/infra/file/{id}/get/a/./x.png` 与 `/get/..%2Fx.png` 都是 HTTP 400（公共 E2E
test_file_content.test_download_paths、test_infra_file.test_download_errors）。除未编码的字符外只看路径，不看
查询串。WebSocket 升级请求同样检查：被拒绝时 `HandshakeH11Protocol` 不升级协议，照常作为 HTTP 请求到这里。
"""

from __future__ import annotations

import re
from urllib.parse import unquote_to_bytes

from starlette.types import ASGIApp, Receive, Scope, Send

# StrictHttpFirewall 默认拒绝的写法（编码字母不分大小写）与 Tomcat 拒绝的编码斜杠、反斜杠
_REJECTED = (
    b";",
    b"%3b",
    b"%2e",
    b"%25",
    b"%2f",
    b"%5c",
    b"%00",
    b"%0a",
    b"%0d",
    b"%e2%80%a8",
    b"%e2%80%a9",
)
# 可打印字符里不能原样出现在路径与查询串中的
_UNSAFE = frozenset(b'"#<>[\\]^`{|}')
_BAD_ESCAPE = re.compile(rb"%(?![0-9A-Fa-f]{2})")
_METHODS = frozenset({"DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"})


def _is_normalized(path: bytes) -> bool:
    """StrictHttpFirewall#isNormalized：没有空段（`//`）、`.` 段与 `..` 段。"""
    if b"//" in path:
        return False
    return all(segment not in (b".", b"..") for segment in path.split(b"/"))


def _is_decodable(path: bytes) -> bool:
    """Tomcat 按 UTF-8 解码路径，百分号编码不完整或字节不合法时失败。"""
    if _BAD_ESCAPE.search(path):
        return False
    try:
        unquote_to_bytes(path).decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _has_unsafe(raw: bytes) -> bool:
    return any(not 0x20 <= byte <= 0x7E or byte in _UNSAFE for byte in raw)


def rejects_path(path: bytes) -> bool:
    """原始请求路径（不含查询串）是否被拒绝。"""
    if _has_unsafe(path):
        return True
    lower = path.lower()
    if any(token in lower for token in _REJECTED):
        return True
    return not _is_normalized(path) or not _is_decodable(path)


def rejects_target(path: bytes, query: bytes) -> bool:
    """原始请求地址是否被拒绝；查询串只检查未编码的字符。"""
    return rejects_path(path) or _has_unsafe(query)


class HttpFirewallMiddleware:
    """最外层的中间件：被拒绝的方法与路径直接返回空响应体，不进入 CORS、访问日志、认证与路由。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            raw: bytes = scope.get("raw_path") or scope["path"].encode("utf-8")
            status = None
            if scope["method"] not in _METHODS:
                status = 501 if scope["method"] == "CONNECT" else 400
            elif rejects_target(raw.partition(b"?")[0], scope.get("query_string", b"")):
                status = 400
            if status is not None:
                await send({"type": "http.response.start", "status": status, "headers": [(b"content-length", b"0")]})
                await send({"type": "http.response.body", "body": b""})
                return
        await self.app(scope, receive, send)
