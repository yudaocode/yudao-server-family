"""平台请求的编码、响应取值与传输：URL 编码与拼接、fastjson 式取值、平台错误文案、网络错误分类，以及响应大小与
不跟随重定向的限制。"""

from __future__ import annotations

import re
import socket
import ssl
from typing import Any, Protocol

import httpx

from app.system.social.provider.codec import JsonNumber, dumps
from app.system.social.provider.types import Source

# 单个响应体读取上限
MAX_RESPONSE_BYTES = 8 << 20
_PLATFORM_CODE_MAX_CHARS = 64
_CONNECT_TIMEOUT = 10.0
TOTAL_TIMEOUT = 30.0


class Send(Protocol):
    """请求平台并解析为 JSON 对象（SocialPlatform 的发送入口，各平台文件经它请求）。"""

    async def __call__(
        self,
        source: Source,
        method: str,
        host: str,
        path_and_query: str,
        headers: dict[str, str],
        body: str | None = None,
    ) -> dict[str, Any]: ...


# ---------- 编码 ----------

_FORM_SAFE = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789*-._")


def form_encode(value: str) -> str:
    """application/x-www-form-urlencoded（同 Rust form_urlencoded）：字母数字与 `*-._` 保留，空格为 `+`。"""
    parts: list[str] = []
    for byte in value.encode("utf-8"):
        if byte in _FORM_SAFE:
            parts.append(chr(byte))
        elif byte == 0x20:
            parts.append("+")
        else:
            parts.append(f"%{byte:02X}")
    return "".join(parts)


def just_auth_encode(value: str) -> str:
    """JustAuth 1.16.7 GlobalAuthUtils#urlEncode：URLEncoder.encode(UTF-8) 后把 `+` 换成 `%20`、`*` 换成 `%2A`。只有
    公众号授权地址的 redirect_uri 用它。"""
    return form_encode(value).replace("+", "%20").replace("*", "%2A")


def query(path: str, params: list[tuple[str, str]]) -> str:
    """服务端请求的查询串（编码）。"""
    return path + "?" + "&".join(form_encode(key) + "=" + form_encode(value) for key, value in params)


def build_url(base: str, params: list[tuple[str, str]]) -> str:
    """JustAuth UrlBuilder#build()：按添加顺序拼接，空值输出为 `key=`，不编码。"""
    separator = "&" if "?" in base else "?"
    return base + separator + "&".join(f"{key}={value}" for key, value in params)


# ---------- 平台响应的取值 ----------

_INT_TEXT = re.compile(r"[+-]?[0-9]+", re.ASCII)
_INT64 = (-(2**63), 2**63 - 1)


def _int32(value: int) -> int:
    """截断成 int32（Rust/Go 的 as i32）。"""
    return (value + 2**31) % 2**32 - 2**31


def get_string(obj: dict[str, Any], key: str) -> str | None:
    """fastjson getString：字符串原样，其它标量转文本，对象与数组写成 JSON，null、缺失为 None。"""
    value = obj.get(key)
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return str.__str__(value)
    return dumps(value)


def get_int(obj: dict[str, Any], key: str) -> int:
    """fastjson getIntValue：数字取整数部分（超出 int64 饱和后截断成 int32），数字文本解析，其它为 0。"""
    value = obj.get(key)
    if isinstance(value, JsonNumber):
        text = str.__str__(value)
        if _INT_TEXT.fullmatch(text) and _INT64[0] <= int(text) <= _INT64[1]:
            return _int32(int(text))
        number = float(text)
        if number != number or number in (float("inf"), float("-inf")):
            return 0
        wide = _INT64[1] if number >= 2**63 else _INT64[0] if number <= -(2**63) else int(number)
        return _int32(wide)
    if isinstance(value, str):
        text = value.strip()
        if _INT_TEXT.fullmatch(text) and -(2**31) <= int(text) <= 2**31 - 1:
            return int(text)
    return 0


def platform_error(code: str | None) -> str:
    """平台返回的错误：只给本地文案与平台错误码，不带平台的 message/errmsg 原文。错误码只保留由字母、数字与 `._-`
    组成且不超过 64 个字符的。"""
    if code is not None and _PLATFORM_CODE.fullmatch(code):
        return f"社交平台返回错误（错误码 {code}）"
    return "社交平台返回错误"


_PLATFORM_CODE = re.compile(rf"[A-Za-z0-9._-]{{1,{_PLATFORM_CODE_MAX_CHARS}}}", re.ASCII)


# ---------- 传输 ----------


class ResponseTooLargeError(Exception):
    pass


def describe(error: BaseException) -> str:
    """网络错误的固定分类，只用于运行日志。不输出底层错误文本：其中可能有请求地址（查询串含密钥、令牌与授权码）、
    本端与远端地址，或平台可控的内容。"""
    if isinstance(error, ResponseTooLargeError):
        return "响应体超过上限"
    if isinstance(error, TimeoutError | httpx.TimeoutException):
        return "超时"
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLCertVerificationError):
            return "证书校验失败"
        if isinstance(current, ssl.SSLError):
            return "TLS 握手失败"
        if isinstance(current, socket.gaierror):
            return "域名解析失败"
        if isinstance(current, ConnectionRefusedError):
            return "连接被拒绝"
        if isinstance(current, ConnectionResetError | httpx.RemoteProtocolError | httpx.ReadError):
            return "连接被关闭"
        current = current.__cause__ or current.__context__
    if isinstance(error, httpx.ConnectError):
        return "连接失败"
    return "请求失败"


async def fetch(
    transport: httpx.AsyncBaseTransport | None, method: str, target: str, headers: dict[str, str], body: str | None
) -> tuple[int, bytes]:
    """发送请求，返回状态码与不超过上限的响应体。不跟随重定向、不读代理与 netrc 环境（trust_env=False）。"""
    timeout = httpx.Timeout(TOTAL_TIMEOUT, connect=_CONNECT_TIMEOUT)
    inner = transport or httpx.AsyncHTTPTransport(trust_env=False)
    async with (
        httpx.AsyncClient(
            transport=_DropLocationTransport(inner), trust_env=False, follow_redirects=False, timeout=timeout
        ) as client,
        client.stream(
            method, target, headers=headers, content=None if body is None else body.encode("utf-8")
        ) as response,
    ):
        chunks: list[bytes] = []
        size = 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise ResponseTooLargeError
            chunks.append(chunk)
        return response.status_code, b"".join(chunks)


class _DropLocationTransport(httpx.AsyncBaseTransport):
    """在传输层去掉响应的 Location（同 Go）：httpx 不跟随重定向时也会解析它，无法解析时抛出的错误带原文；去掉后 3xx
    按普通响应处理（非 JSON 失败），也就不可能被跟随。"""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self._inner.handle_async_request(request)
        if "location" in response.headers:
            del response.headers["location"]
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()
