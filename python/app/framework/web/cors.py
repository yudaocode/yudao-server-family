"""跨域，对应 Java YudaoWebAutoConfiguration#corsFilterBean（Spring CorsFilter + DefaultCorsProcessor）：

允许任意来源模式、任意请求头与方法，携带凭据，不设置 Max-Age。预检请求直接返回 200 空响应体；多个值用 `,` 连接。
不是跨域的请求也带 Vary。
"""

from __future__ import annotations

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_VARY = ("Origin", "Access-Control-Request-Method", "Access-Control-Request-Headers")


class CorsMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        cors_headers: list[tuple[str, str]] = [("Vary", value) for value in _VARY]

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                mutable = MutableHeaders(scope=message)
                for key, value in cors_headers:
                    if key == "Vary":
                        mutable.append(key, value)
                    else:
                        mutable[key] = value
            await send(message)

        if not origin or _same_origin(scope, headers, origin):
            await self.app(scope, receive, send_with_cors)
            return
        request_method = headers.get("access-control-request-method")
        preflight = scope["method"] == "OPTIONS" and bool(request_method)
        cors_headers.append(("Access-Control-Allow-Origin", origin))
        if preflight:
            assert request_method is not None
            cors_headers.append(("Access-Control-Allow-Methods", request_method))
            requested = [
                part.strip()
                for value in headers.getlist("access-control-request-headers")
                for part in value.split(",")
                if part.strip()
            ]
            if requested:
                cors_headers.append(("Access-Control-Allow-Headers", ",".join(requested)))
        cors_headers.append(("Access-Control-Allow-Credentials", "true"))
        if preflight:
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in cors_headers]
                    + [(b"content-length", b"0")],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return
        await self.app(scope, receive, send_with_cors)


def _same_origin(scope: Scope, headers: Headers, origin: str) -> bool:
    """CorsUtils#isCorsRequest：Origin 与请求的协议、主机、端口一致时不是跨域请求。"""
    scheme = scope.get("scheme", "http")
    host = headers.get("host", "")
    return origin.lower() == f"{scheme}://{host}".lower()
