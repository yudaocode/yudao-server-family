"""读取请求：`@RequestBody` 的 VO 绑定、Servlet 参数（查询串与表单体）、客户端 IP 与 User-Agent。"""

from __future__ import annotations

import codecs
import functools
import types
import typing
from collections.abc import Mapping
from datetime import UTC, tzinfo
from typing import Any, get_args, get_origin
from urllib.parse import parse_qsl, unquote_plus

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from starlette.requests import Request

from app.framework.common.exception import ServiceException, missing_param
from app.framework.common.util.text import trim_control
from app.framework.web.body import (
    MAX_BODY_BYTES,
    FieldType,
    decode_object,
    is_json_content_type,
    request_body_missing,
    unsupported_content_type,
)
from app.framework.web.multipart import multipart_form
from app.framework.web.validation import validate

FORM_MAX_POST_SIZE = 2 * 1024 * 1024
_FORM_CONTENT_TYPE = "application/x-www-form-urlencoded"
# FormContentFilter#HTTP_METHODS
_FORM_CONTENT_METHODS = frozenset({"PUT", "PATCH", "DELETE"})
# String#trim 去掉的字符：不大于 U+0020 的字符
_JAVA_TRIM = "".join(chr(code) for code in range(0x21))
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


class ReqModel(BaseModel):
    """请求 VO 的公共基类：字段按 camelCase 别名读取。

    整数字段须用 `Annotated[int | None, Int32]` 等标出 Java 类型。
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


# 字段的 Java 类型标记（放在 Annotated 的元数据里）
Int32 = FieldType.INTEGER
Int64 = FieldType.LONG
# Short、Byte（生成代码）：字段类型写 `int | None`，按 Jackson 的窄类型范围转换（Byte 的 128～255 回绕成负数）
Int16 = FieldType.SHORT
Int8 = FieldType.BYTE
# Set<Long>、List<Long>：字段类型写 `list[int | None]`，null 成员原位保留为 None
Int64List = FieldType.LONG_LIST
# LocalDateTime：字段类型写 `datetime | None`（服务时区的带时区时间）
DateTime = FieldType.DATE_TIME
# LocalDate、LocalTime：字段类型写 `date | None`、`time | None`（响应分别输出 [年,月,日]、[时,分(,秒(,纳秒))]）
LocalDate = FieldType.LOCAL_DATE
LocalTime = FieldType.LOCAL_TIME
# BigDecimal：字段类型写 `Decimal | None`，绑定时按 Jackson 转换（空白为 null）
JavaDecimal = FieldType.DECIMAL
# Double、Float：字段类型写 `float | None`，绑定时按 Jackson 转换（Float 舍入到单精度，越界为 Infinity）
JavaDouble = FieldType.DOUBLE
JavaFloat = FieldType.FLOAT
# List<String>：字段类型写 `list[str] | None`
StringList = FieldType.STRING_LIST
# List<String>，null 成员原位保留为 None：字段类型写 `list[str | None] | None`
NullableStringList = FieldType.NULLABLE_STRING_LIST
# Map<String, Object>：字段类型写 `dict[str, Any] | None`
JavaMap = FieldType.MAP


@functools.cache
def field_types(model: type[ReqModel]) -> Mapping[str, FieldType]:
    """JSON 名字到 Java 类型：str 为 String、bool 为 Boolean，整数须显式标出 Integer 或 Long。"""
    result: dict[str, FieldType] = {}
    for name, info in model.model_fields.items():
        marker = next((item for item in info.metadata if isinstance(item, FieldType)), None)
        base = _unwrap_optional(info.annotation)
        if marker is None:
            if base is str:
                marker = FieldType.STRING
            elif base is bool:
                marker = FieldType.BOOLEAN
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
    values = decode_object(body, field_types(model), _time_zone(request))
    instance = model.model_validate(values)
    validate(instance)
    return instance


async def decode_json[M: ReqModel](request: Request, model: type[M]) -> M:
    """对应不带 `@Valid` 的 `@RequestBody`：只做类型转换，不校验。"""
    body = await read_json_body(request)
    return model.model_validate(decode_object(body, field_types(model), _time_zone(request)))


def _time_zone(request: Request) -> tzinfo:
    """LocalDateTime 字段按服务时区解析（应用启动时写入 app.state.time_zone）。"""
    zone: tzinfo = getattr(request.app.state, "time_zone", UTC)
    return zone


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
    """读取请求体，超过 32 MiB（家族自定，同 Go `maxBodyBytes`）报「请求体过大」。声明的长度超限时同样先读完上限加 1
    字节（丢弃、不缓存）再拒绝，同 Go 的 `LimitReader(maxBodyBytes+1)`：否则客户端还在上传时连接就被关闭，收到的是
    Broken pipe 而不是 400 响应。"""
    cached: bytes | None = getattr(request, "_body", None)
    if cached is not None:
        return cached
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        discarded = 0
        async for chunk in request.stream():
            discarded += len(chunk)
            if discarded > MAX_BODY_BYTES:
                break
        raise ServiceException(400, "请求体过大，请调整后重试")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise ServiceException(400, "请求体过大，请调整后重试")
        chunks.append(chunk)
    body = b"".join(chunks)
    request._body = body
    return body


class Params:
    """Servlet `getParameterValues`：查询串在前，再接 urlencoded 表单体或 multipart 表单部件的参数（JSON 体不算
    参数）。PUT、PATCH、DELETE 的表单由 Spring FormContentFilter 包装，名字与同名的值同样查询串在前
    （FormContentRequestWrapper）。"""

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
        form = multipart_form(request.scope)
        if form is not None:
            pairs.extend(form.pairs)
        params = cls(pairs)
        request.state.yudao_params = params
        return params

    @classmethod
    def cache(cls, state: dict[str, Any], pairs: list[tuple[str, str]]) -> Params:
        """按已读出的参数建好并放进请求 state（API 日志中间件在进入路由前读取，之后 `Params.of` 直接复用）。"""
        params = cls(pairs)
        state["yudao_params"] = params
        return params

    def items(self) -> Mapping[str, list[str]]:
        """按名字首次出现的顺序排列的全部参数。"""
        return self._values

    def all(self, name: str) -> list[str] | None:
        """全部原始值；`name` 完全不存在时回退读取 `name[]`（Spring RequestParamMethodArgumentResolver）。"""
        if name in self._values:
            return self._values[name]
        return self._values.get(name + "[]")

    def all_exact(self, name: str) -> list[str]:
        """完全同名的全部值，不回退 `name[]`（查询对象按属性路径绑定，如 `createTime[0]`）。"""
        return self._values.get(name, [])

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

    def required_string_list(self, name: str) -> list[str]:
        """`@RequestParam("name") List<String>`：单个值按 `,` 拆分、各段按 String#trim 去掉首尾空白
        （StringToCollectionConverter），空串为空集合；多个值逐个原样保留（ArrayToCollectionConverter）。缺参报
        「请求参数缺失:name」。"""
        values = self.all(name)
        if not values:
            raise missing_param(name)
        if len(values) > 1:
            return list(values)
        if values[0] == "":
            return []
        return [trim_control(part) for part in values[0].split(",")]


def reads_form_body(method: str, content_type: str | None, declared_length: str | None) -> bool:
    """`application/x-www-form-urlencoded` 表单体是否作为参数读取：POST 由 Tomcat 读取，声明的长度超过 maxPostSize
    2 MiB 时不读；PUT、PATCH、DELETE 由 Spring Boot 默认启用的 FormContentFilter 读取（Java 不限长度，这里同样按
    2 MiB 上限保护内存，见 python/AGENTS.md 第 13 节）。"""
    if method != "POST" and method not in _FORM_CONTENT_METHODS:
        return False
    if (content_type or "").split(";", 1)[0].strip().lower() != _FORM_CONTENT_TYPE:
        return False
    return not (declared_length is not None and declared_length.isdigit() and int(declared_length) > FORM_MAX_POST_SIZE)


def form_body_pairs(body: bytes, method: str = "POST", content_type: str | None = None) -> list[tuple[str, str]]:
    """表单体参数；实际长度超过上限时没有表单参数。POST 按 Tomcat 解析（Spring Boot 默认强制请求编码 UTF-8）；
    其它方法按 FormHttpMessageConverter#read：按 Content-Type 的 charset 解码（没有时 UTF-8），按 `&` 切分，各段去掉
    首尾空白（String#trim）后丢弃空段；没有 `=` 的段 Java 记为 null 值（绑定按缺参，日志里为 `null`），这里不取。"""
    if len(body) > FORM_MAX_POST_SIZE:
        return []
    if method == "POST":
        return parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True)
    charset = _form_charset(content_type)
    pairs: list[tuple[str, str]] = []
    for token in body.decode(charset, "replace").split("&"):
        token = token.strip(_JAVA_TRIM)
        name, sep, value = token.partition("=")
        if token and sep:
            pairs.append((unquote_plus(name, charset, "replace"), unquote_plus(value, charset, "replace")))
    return pairs


def _form_charset(content_type: str | None) -> str:
    """Content-Type 的 charset 参数；没有或 Python 不认识时用 UTF-8（Java 不认识时过滤器抛异常，
    见 python/AGENTS.md 第 13 节）。"""
    for param in (content_type or "").split(";")[1:]:
        name, _, value = param.partition("=")
        if name.strip().lower() == "charset":
            charset = value.strip().strip('"')
            try:
                return codecs.lookup(charset).name
            except LookupError:
                return "utf-8"
    return "utf-8"


async def _form_pairs(request: Request) -> list[tuple[str, str]]:
    content_type = request.headers.get("content-type")
    if not reads_form_body(request.method, content_type, request.headers.get("content-length")):
        return []
    try:
        body = await read_body(request)
    except ServiceException:
        return []
    return form_body_pairs(body, request.method, content_type)


_URL_ENCODE_SAFE = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-*_")


def java_url_encode(text: str) -> str:
    """java.net.URLEncoder#encode(s, UTF_8)：字母、数字与 `.-*_` 不变，空格为 `+`，其余按 UTF-8 字节写成大写的
    %XX（单独的代理码元按 `?` 编码）。"""
    parts: list[str] = []
    for byte in text.encode("utf-8", "replace"):
        if byte in _URL_ENCODE_SAFE:
            parts.append(chr(byte))
        elif byte == 0x20:
            parts.append("+")
        else:
            parts.append(f"%{byte:02X}")
    return "".join(parts)


async def form_post_body(request: Request) -> str | None:
    """Spring 6.2 `ServletServerHttpRequest#getBody` 对表单 POST 的处理（`@RequestBody String` 读到的请求体）：
    Content-Type 含 `application/x-www-form-urlencoded`（区分大小写）的 POST 不读原始请求体，而是按参数表（查询串在前，
    再接表单体）重新拼成 `名=值&…`，名与值按 java_url_encode 编码。不是表单 POST 时为 None，由调用方读原始请求体。"""
    if request.method != "POST" or _FORM_CONTENT_TYPE not in (request.headers.get("content-type") or ""):
        return None
    params = await Params.of(request)
    pairs = [(name, value) for name, values in params.items().items() for value in values]
    return "&".join(f"{java_url_encode(name)}={java_url_encode(value)}" for name, value in pairs)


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
