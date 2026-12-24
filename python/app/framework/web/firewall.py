"""请求方法与地址的两道检查，被拒绝的请求除 CONNECT 外都是 HTTP 400：

- `ConnectorMiddleware` 对应 Tomcat 10.1 连接器，放在最外层，不带 CORS 响应头，也不写访问日志：路径与查询串里原样写出
  的 `"`、`<`、`[`、`{` 等字符与反斜杠，ASCII 可打印字符以外的字节；路径里的编码斜杠 `%2F`（encodedSolidusHandling 默认
  reject）、编码反斜杠 `%5C`、空字符 `%00`，不完整的百分号编码，解码后不是 UTF-8，`/../` 越过根目录；方法 TRACE 与
  CONNECT（501）。Java 的响应体是 Tomcat 的 HTML 错误页（TRACE 为空），这里都为空；
- `HttpFirewallMiddleware` 对应 Spring Security 6 默认的 StrictHttpFirewall，在 CORS、访问日志之内，认证之前：GET、POST
  等七种以外的方法，响应体为空；原始请求 URI 不是规范路径（`//`、`/./`、`/../`、以 `/.` 或 `/..` 结尾），含分号、编码
  的句点或百分号、换行、回车与 U+2028、U+2029，Java 转到 /error 后按未登录写出 401 的 JSON。

除未编码的字符外只看路径，不看查询串。每种写法由哪一段拒绝、响应体是否为空，以固定 Java 依赖的实跑样本
tests/framework/fixtures/http_firewall_probe.tsv 为准；响应体与响应头另以 Java 9be291b8 完整服务的实跑为准。

WebSocket 升级请求同样检查：被拒绝时 `HandshakeH11Protocol` 不升级协议，照常作为 HTTP 请求到这里。
"""

from __future__ import annotations

import re
from urllib.parse import unquote_to_bytes

from starlette.types import ASGIApp, Receive, Scope, Send

from app.framework.common.exception import UNAUTHORIZED
from app.framework.web.result import error

# 可打印字符里不能原样出现在路径与查询串中的
_UNSAFE = frozenset(b'"#<>[\\]^`{|}')
_PATH_PARAMETER = re.compile(rb";[^/]*")
_BAD_ESCAPE = re.compile(rb"%(?![0-9A-Fa-f]{2})")
# StrictHttpFirewall 默认拒绝的写法（编码字母不分大小写）
_REJECTED = (b";", b"%3b", b"%2e", b"%25", b"%0a", b"%0d", b"%e2%80%a8", b"%e2%80%a9")
_METHODS = frozenset({"DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"})


def _has_unsafe(raw: bytes) -> bool:
    return any(not 0x20 <= byte <= 0x7E or byte in _UNSAFE for byte in raw)


def _stays_under_root(path: bytes) -> bool:
    """CoyoteAdapter#normalize：以 `/` 开头，逐段处理时 `..` 不越过根目录。"""
    if not path.startswith(b"/"):
        return False
    depth = 0
    for segment in path.split(b"/"):
        if segment == b"..":
            depth -= 1
            if depth < 0:
                return False
        elif segment not in (b"", b"."):
            depth += 1
    return True


def rejected_by_connector(path: bytes, query: bytes) -> bool:
    """Tomcat 连接器是否拒绝这个原始请求地址；路径参数（`;` 到下一个 `/`）在解码之前去掉。"""
    if _has_unsafe(path) or _has_unsafe(query):
        return True
    path = _PATH_PARAMETER.sub(b"", path)
    lower = path.lower()
    if _BAD_ESCAPE.search(path) or b"%2f" in lower or b"%5c" in lower or b"%00" in lower:
        return True
    decoded = unquote_to_bytes(path)
    try:
        decoded.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return not _stays_under_root(decoded)


def rejected_by_firewall(path: bytes) -> bool:
    """StrictHttpFirewall 是否拒绝这个原始请求路径：含禁用的写法，或有空段（`//`）、`.` 段、`..` 段。"""
    lower = path.lower()
    if any(token in lower for token in _REJECTED) or b"//" in path:
        return True
    return any(segment in (b".", b"..") for segment in path.split(b"/"))


def rejects_target(path: bytes, query: bytes) -> bool:
    """原始请求地址是否被其中一段拒绝。"""
    return rejected_by_connector(path, query) or rejected_by_firewall(path)


def _raw_path(scope: Scope) -> bytes:
    raw: bytes = scope.get("raw_path") or scope["path"].encode("utf-8")
    return raw.partition(b"?")[0]


async def _reject(send: Send, status: int, *headers: tuple[bytes, bytes]) -> None:
    await send({"type": "http.response.start", "status": status, "headers": [(b"content-length", b"0"), *headers]})
    await send({"type": "http.response.body", "body": b""})


class ConnectorMiddleware:
    """最外层的中间件，对应 Tomcat 连接器。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
        elif scope["method"] == "CONNECT":
            await _reject(send, 501)
        elif rejected_by_connector(_raw_path(scope), scope.get("query_string", b"")):
            await _reject(send, 400)
        elif scope["method"] == "TRACE":
            await _reject(send, 400, (b"allow", b"HEAD, DELETE, POST, GET, OPTIONS, PUT"))
        else:
            await self.app(scope, receive, send)


class HttpFirewallMiddleware:
    """放在访问日志之内、系统异常兜底之外，对应 StrictHttpFirewall：先查方法，再查路径。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
        elif scope["method"] not in _METHODS:
            await _reject(send, 400)
        elif rejected_by_firewall(_raw_path(scope)):
            response = error(UNAUTHORIZED.code, UNAUTHORIZED.msg)
            response.status_code = 400
            await response(scope, receive, send)
        else:
            await self.app(scope, receive, send)
