"""读取请求：`@RequestBody` 的 VO 绑定、Servlet 参数（查询串与表单体）、客户端 IP 与 User-Agent。"""

from __future__ import annotations

import functools
import types
import typing
from collections.abc import Mapping
from typing import Any, get_args, get_origin
from urllib.parse import parse_qsl

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from starlette.requests import Request

from app.framework.exception import ServiceException, missing_param
from app.framework.web.body import (
    MAX_BODY_BYTES,
    JavaType,
    decode_object,
    is_json_content_type,
    request_body_missing,
    unsupported_content_type,
)
from app.framework.web.validation import validate

FORM_MAX_POST_SIZE = 2 * 1024 * 1024
_FORM_CONTENT_TYPE = "application/x-www-form-urlencoded"
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


class ReqModel(BaseModel):
    """请求 VO 的公共基类：字段按 camelCase 别名读取。

    整数字段须用 `Annotated[int | None, JavaInteger]` 等标出 Java 类型。
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


# 字段的 Java 类型标记（放在 Annotated 的元数据里）
JavaInteger = JavaType.INTEGER
JavaLong = JavaType.LONG


@functools.cache
def java_fields(model: type[ReqModel]) -> Mapping[str, JavaType]:
    """JSON 名字到 Java 类型：str 为 String、bool 为 Boolean，整数须显式标出 Integer 或 Long。"""
    result: dict[str, JavaType] = {}
    for name, info in model.model_fields.items():
        marker = next((item for item in info.metadata if isinstance(item, JavaType)), None)
        base = _unwrap_optional(info.annotation)
        if marker is None:
            if base is str:
                marker = JavaType.STRING
            elif base is bool:
                marker = JavaType.BOOLEAN
            else:
                raise TypeError(f"{model.__name__}.{name} 需要标出 Java 类型")
        result[info.alias or name] = marker
    return result


def _unwrap_optional(annotation: Any) -> Any:
    if get_origin(annotation) in (typing.Union, types.UnionType):
        args = [arg for arg in get_args(annotation) if arg is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


async def bind_json[M: ReqModel](request: Request, model: type[M]) -> M:
    """对应 `@RequestBody @Valid`：要求 JSON 内容类型，按 Java 字段类型转换后按声明顺序校验。"""
    body = await read_json_body(request)
    values = decode_object(body, java_fields(model))
    instance = model.model_validate(values)
    validate(instance)
    return instance


async def decode_json[M: ReqModel](request: Request, model: type[M]) -> M:
    """对应不带 `@Valid` 的 `@RequestBody`：只做类型转换，不校验。"""
    body = await read_json_body(request)
    return model.model_validate(decode_object(body, java_fields(model)))


async def read_json_body(request: Request) -> bytes:
    """Spring MVC 6.2 AbstractMessageConverterMethodArgumentResolver#readWithMessageConverters 的内容类型判定。

    - JSON 内容类型：读取请求体（空体由 decode_object 报「request body 缺失」）；
    - 没有 Content-Type（或为空串）且没有请求体：按缺少请求体处理；
    - 其它情况在 POST、PUT、PATCH 下报内容类型不支持（没有 Content-Type 时按 application/octet-stream），
      别的方法按缺少请求体处理。
    """
    content_type = request.headers.get("content-type") or None
    if is_json_content_type(content_type):
        return await read_body(request)
    if content_type is None and not await read_body(request):
        raise request_body_missing()
    if request.method in _BODY_METHODS:
        raise unsupported_content_type(content_type)
    raise request_body_missing()


async def read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise ServiceException(400, "请求体过大，请调整后重试")
    chunks: list[bytes] = []
    size = 0
    cached: bytes | None = getattr(request, "_body", None)
    if cached is not None:
        return cached
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise ServiceException(400, "请求体过大，请调整后重试")
        chunks.append(chunk)
    body = b"".join(chunks)
    request._body = body
    return body


class Params:
    """Servlet `getParameterValues`：查询串在前，再接 POST 的 urlencoded 表单体参数（JSON 体不算参数）。"""

    def __init__(self, pairs: list[tuple[str, str]]) -> None:
        self._values: dict[str, list[str]] = {}
        for key, value in pairs:
            self._values.setdefault(key, []).append(value)

    @classmethod
    async def of(cls, request: Request) -> Params:
        cached: Params | None = getattr(request.state, "yudao_params", None)
        if cached is not None:
            return cached
        pairs = parse_qsl(request.url.query, keep_blank_values=True)
        pairs.extend(await _form_pairs(request))
        params = cls(pairs)
        request.state.yudao_params = params
        return params

    def all(self, name: str) -> list[str] | None:
        """全部原始值；`name` 完全不存在时回退读取 `name[]`（Spring RequestParamMethodArgumentResolver）。"""
        if name in self._values:
            return self._values[name]
        return self._values.get(name + "[]")

    def first(self, name: str) -> str | None:
        """Servlet `getParameter`：完全同名的第一个值，不回退 `name[]`；缺参为 None。"""
        values = self._values.get(name)
        return values[0] if values else None

    def string(self, name: str) -> str | None:
        """`@RequestParam(required = false) String`：多个值用 `,` 连接；缺参为 None。"""
        values = self.all(name)
        return None if values is None else ",".join(values)

    def required_string(self, name: str) -> str:
        """`@RequestParam String name`：缺参报「请求参数缺失:name」。"""
        value = self.string(name)
        if value is None:
            raise missing_param(name)
        return value


async def _form_pairs(request: Request) -> list[tuple[str, str]]:
    """Tomcat 只在 POST 时读取 `application/x-www-form-urlencoded` 表单体，上限 maxPostSize 2 MiB。

    超限时没有表单参数。
    """
    if request.method != "POST":
        return []
    content_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if content_type != _FORM_CONTENT_TYPE:
        return []
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > FORM_MAX_POST_SIZE:
        return []
    try:
        body = await read_body(request)
    except ServiceException:
        return []
    if len(body) > FORM_MAX_POST_SIZE:
        return []
    return parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True)


async def request_param(request: Request, name: str) -> str:
    return (await Params.of(request)).required_string(name)


_IP_HEADERS = (
    "X-Forwarded-For",
    "X-Real-IP",
    "Proxy-Client-IP",
    "WL-Proxy-Client-IP",
    "HTTP_CLIENT_IP",
    "HTTP_X_FORWARDED_FOR",
)


def client_ip(request: Request) -> str:
    """Hutool ServletUtil#getClientIP：依次读代理头，取第一个非 unknown 的地址，最后用连接地址。"""
    for header in _IP_HEADERS:
        value = request.headers.get(header)
        if not value:
            continue
        for part in value.split(","):
            part = part.strip()
            if part and part.lower() != "unknown":
                return part
    return request.client.host if request.client else ""


def user_agent(request: Request) -> str:
    return request.headers.get("user-agent", "")
