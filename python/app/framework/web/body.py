"""`@RequestBody` 的 JSON 解析，按固定 Java DTO 的字段类型做 Jackson 2.21.4 默认的标量转换（规则同 Go
`web.DecodeJSON`，那里有逐条实跑的清单）。

- String 字段：字符串原样保留（含空串、"null"）；数字保留原文、布尔转成文本；对象、数组报「请求参数类型错误:字段」。
- Integer/Long 字段：JSON 整数原样，超出范围按系统异常；JSON 浮点先按未截断的值判断范围（越界按系统异常），再向零
  截断。字符串按 Java String#trim 去掉首尾 <= U+0020 的字符后，空串与 "null" 视为 null；按 Integer.parseInt /
  Long.parseLong 解析（可带一个正负号，BMP 内的 Unicode 十进制数字都算）；失败报「请求参数类型错误:去空白后的原值」。
  布尔、对象、数组报「请求参数类型错误:字段」。
- Boolean 字段：布尔；JSON 整数非 0 为 true；JSON 浮点报「请求参数类型错误:字段」；字符串 trim 后只认
  true/True/TRUE、false/False/FALSE，空串与 "null" 视为 null，其它报「请求参数类型错误:原值」。
- 成员按文档顺序逐个读取、逐个转换：第一个错误即返回，之后的输入（包括语法错误）不再看；同名成员最后一个生效；
  未知成员忽略但仍须是合法 JSON。根对象读完后的输入不解析（FAIL_ON_TRAILING_TOKENS 默认关闭）。
- 开头的 UTF-8 BOM 跳过。空请求体与 `null`：「请求参数类型错误: request body 缺失」；只有 JSON 空白：
  「请求参数类型错误」；根值不是对象：「请求参数类型错误」；JSON 语法错误按系统异常。
"""

from __future__ import annotations

import enum
import json
import unicodedata
from collections.abc import Callable, Iterator, Mapping
from decimal import Decimal
from typing import Any

from app.framework.exception import BAD_REQUEST, ServiceException, type_mismatch
from app.framework.security import java_trim

MAX_BODY_BYTES = 32 * 1024 * 1024
_JSON_WHITESPACE = " \t\n\r"
_INT_RANGE = (-(2**31), 2**31 - 1)
_LONG_RANGE = (-(2**63), 2**63 - 1)


class JavaType(enum.Enum):
    STRING = "String"
    INTEGER = "Integer"
    LONG = "Long"
    BOOLEAN = "Boolean"


class JsonSyntaxError(ValueError):
    """JSON 语法错误（Jackson JsonParseException），按系统异常处理。错误信息不带原文。"""


def _reject_constant(name: str) -> Any:
    raise ValueError(f"非法的 JSON 字面量 {name}")


_scanstring: Callable[[str, int, bool], tuple[str, int]] = json.decoder.scanstring  # type: ignore[attr-defined]
_DECODER = json.JSONDecoder(parse_float=Decimal, parse_constant=_reject_constant)


def request_body_missing() -> ServiceException:
    return ServiceException(BAD_REQUEST.code, "请求参数类型错误: request body 缺失")


def is_json_content_type(content_type: str | None) -> bool:
    if not content_type:
        return False
    media = content_type.split(";", 1)[0].strip().lower()
    return media == "application/json" or (media.startswith("application/") and media.endswith("+json"))


def unsupported_content_type(content_type: str | None) -> ServiceException:
    shown = content_type or "application/octet-stream"
    return ServiceException(BAD_REQUEST.code, f"请求类型不正确:Content-Type '{shown}' is not supported")


def decode_object(body: bytes, fields: Mapping[str, JavaType]) -> dict[str, Any]:
    """把 JSON 对象按字段类型转换，返回出现过的已知字段（null 为 None）。"""
    if not body:
        raise request_body_missing()
    if body.startswith(b"\xef\xbb\xbf"):
        body = body[3:]
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as error:
        raise JsonSyntaxError("请求体不是合法的 UTF-8") from error
    if not text.strip(_JSON_WHITESPACE):
        raise type_mismatch()
    result: dict[str, Any] = {}
    for name, value, raw in _members(text):
        java_type = fields.get(name)
        if java_type is None:
            continue
        result[name] = convert_scalar(java_type, value, raw, name)
    return result


def _skip(text: str, index: int) -> int:
    while index < len(text) and text[index] in _JSON_WHITESPACE:
        index += 1
    return index


def _value_at(text: str, index: int) -> tuple[Any, int]:
    try:
        return _DECODER.raw_decode(text, index)
    except (json.JSONDecodeError, ValueError, RecursionError) as error:
        raise JsonSyntaxError("JSON 请求体语法错误") from error


def _members(text: str) -> Iterator[tuple[str, Any, str]]:
    index = _skip(text, 0)
    if text[index] != "{":
        value, _ = _value_at(text, index)
        if value is None:
            raise request_body_missing()
        raise type_mismatch()
    index = _skip(text, index + 1)
    if index < len(text) and text[index] == "}":
        return
    while True:
        if index >= len(text) or text[index] != '"':
            raise JsonSyntaxError("JSON 请求体语法错误")
        try:
            name, index = _scanstring(text, index + 1, True)
        except json.JSONDecodeError as error:
            raise JsonSyntaxError("JSON 请求体语法错误") from error
        index = _skip(text, index)
        if index >= len(text) or text[index] != ":":
            raise JsonSyntaxError("JSON 请求体语法错误")
        index = _skip(text, index + 1)
        if index >= len(text):
            raise JsonSyntaxError("JSON 请求体语法错误")
        value, end = _value_at(text, index)
        yield name, value, text[index:end]
        index = _skip(text, end)
        if index < len(text) and text[index] == ",":
            index = _skip(text, index + 1)
            continue
        if index < len(text) and text[index] == "}":
            return
        raise JsonSyntaxError("JSON 请求体语法错误")


def convert_scalar(java_type: JavaType, value: Any, raw: str, path: str) -> Any:
    """按 Jackson 默认规则把一个 JSON 值转换成目标 Java 类型；得到 null 时返回 None。"""
    if value is None:
        return None
    if java_type is JavaType.STRING:
        if isinstance(value, str):
            return value
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, int | Decimal):
            return raw
        raise type_mismatch(path)
    if java_type in (JavaType.INTEGER, JavaType.LONG):
        low, high = _INT_RANGE if java_type is JavaType.INTEGER else _LONG_RANGE
        if isinstance(value, bool):
            raise type_mismatch(path)
        if isinstance(value, int):
            if not low <= value <= high:
                raise ValueError(f"字段 {path} 的数值超出 {java_type.value} 范围")
            return value
        if isinstance(value, Decimal):
            if low <= value <= high:
                return int(value)  # 向零截断
            if java_type is JavaType.LONG and float(value) == 2.0**63:
                return high
            raise ValueError(f"字段 {path} 的数值超出 {java_type.value} 范围")
        if isinstance(value, str):
            text = java_trim(value)
            if text in ("", "null"):
                return None
            parsed = parse_java_int(text, low, high)
            if parsed is None:
                raise type_mismatch(text)
            return parsed
        raise type_mismatch(path)
    if java_type is JavaType.BOOLEAN:
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            return value != 0
        if isinstance(value, str):
            text = java_trim(value)
            if text in ("", "null"):
                return None
            if text in ("true", "True", "TRUE"):
                return True
            if text in ("false", "False", "FALSE"):
                return False
            raise type_mismatch(text)
        raise type_mismatch(path)
    raise TypeError(f"不支持的字段类型 {java_type}")


def parse_java_int(text: str, low: int, high: int) -> int | None:
    """Integer.parseInt / Long.parseLong：可带一个正负号，数字可以是 BMP 内任意 Unicode 十进制数字（前导零照常）。

    与 Java 一样逐位累加、每一步检查目标宽度，越界立即失败：中间值不超过目标宽度乘 10，任意长的数字串都是线性时间。
    """
    if not text:
        return None
    negative = text[0] == "-"
    digits = text[1:] if text[0] in "+-" else text
    if not digits:
        return None
    limit = -low if negative else high
    total = 0
    for ch in digits:
        if ord(ch) > 0xFFFF or not ch.isdecimal():
            return None
        total = total * 10 + unicodedata.decimal(ch)
        if total > limit:
            return None
    return -total if negative else total
