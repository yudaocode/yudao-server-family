"""任意 JSON 值在 Java 侧的对象模型，对应 Jackson 2.21.4 把 JSON 读成 `Map<String, Object>`
（UntypedObjectDeserializer）、yudao 的 ObjectMapper 再写回 JSON，以及这些对象的 `Object#toString`（规则同 Go 参照
`framework/javajson`）。

值用 Python 原生类型表示：null 为 None，Boolean 为 bool，String 为 str，Integer、Long、BigInteger 为 int（按大小区分，
Jackson 取能装下的最小类型），Double 为 float，LinkedHashMap 为 dict（保持键的顺序），ArrayList 为 list。

- 读取：重复的键保留第一次出现的位置、取最后的值；整数 -0 为 0；带小数点或指数的为 Double（溢出为 ±Infinity）；
  超出 Jackson 默认的 StreamReadConstraints（嵌套 1000 层、数字 1000 位、属性名 50000、字符串 20000000 个 UTF-16 码元）
  时报错（JSON 处理异常，按系统异常）。
- 写出：Long 不在 (-2^53+1, 2^53-1) 开区间内时写成字符串（yudao NumberSerializer），Integer、BigInteger 照写数字；
  Double 按 Java `Double#toString`，非有限值写成字符串；字符串按 Jackson 的转义。
- toString：String 原样，数字与布尔按 Java 文本，Map 为 `{k=v, k2=v2}`，List 为 `[a, b]`，嵌套的 null 为 `null`。

JDK 17 的 `Double#toString` 个别值不是最短十进制（如 1e23），这类值与 Java 不同（python/AGENTS.md 第 13 节）。
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from app.framework.apilog.json_sanitize import double_text, quote_json
from app.framework.common.util.text import utf16_length

type JsonValue = bool | str | int | float | list[JsonValue] | dict[str, JsonValue] | None

MAX_DEPTH = 1000
MAX_NUMBER_LEN = 1000
MAX_NAME_LEN = 50_000
MAX_STRING_LEN = 20_000_000
_INT64 = (-(2**63), 2**63 - 1)
_MAX_SAFE_INTEGER = 9007199254740991
_SPACES = " \t\n\r"


class JsonValueError(ValueError):
    """JSON 读取失败或超出 Jackson 的读取上限（Java 侧 JsonProcessingException，按系统异常）。错误信息不带原文。"""


class NumberText(str):
    """JSON 数字的原文（`parse_first(keep_number_text=True)` 时数字保留为它）。"""

    __slots__ = ()


def _reject_constant(name: str) -> Any:
    raise JsonValueError(f"非法的 JSON 字面量 {name}")


_RAW_DECODER = json.JSONDecoder(parse_int=NumberText, parse_float=NumberText, parse_constant=_reject_constant)


def _number(text: str) -> int | float:
    """JsonParser#getNumberType：整数为 Integer、Long 或 BigInteger，带 `.`、`e`、`E` 的为 Double。"""
    if sum(ch.isdigit() for ch in text) > MAX_NUMBER_LEN:
        raise JsonValueError("数字超出 Jackson 的长度上限")
    if any(ch in text for ch in ".eE"):
        return float(text)  # 溢出为 ±inf，同 Java Double.parseDouble
    return int(text)


def _check_string(text: str, limit: int) -> None:
    if len(text) > limit // 2 and utf16_length(text) > limit:
        raise JsonValueError("字符串超出 Jackson 的长度上限")


def _convert(value: Any, depth: int, number: Callable[[Any], JsonValue]) -> JsonValue:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, NumberText | Decimal | int):
        return number(value)
    if isinstance(value, str):
        _check_string(value, MAX_STRING_LEN)
        return value
    if depth + 1 > MAX_DEPTH:
        raise JsonValueError("嵌套超出 Jackson 的深度上限")
    if isinstance(value, dict):
        # 属性名按 UTF-8 字节数计（Spring 按字节交给 UTF8StreamJsonParser，同 Go 参照）
        for key in value:
            if len(key) > MAX_NAME_LEN // 4 and len(key.encode("utf-8", "surrogatepass")) > MAX_NAME_LEN:
                raise JsonValueError("属性名超出 Jackson 的长度上限")
        return {key: _convert(item, depth + 1, number) for key, item in value.items()}
    if isinstance(value, list):
        return [_convert(item, depth + 1, number) for item in value]
    raise JsonValueError(f"不支持的 JSON 值类型 {type(value).__name__}")


def _body_number(value: Any) -> JsonValue:
    if isinstance(value, Decimal):
        if sum(ch.isdigit() for ch in str(value)) > MAX_NUMBER_LEN:
            raise JsonValueError("数字超出 Jackson 的长度上限")
        return float(value)
    if isinstance(value, NumberText):
        return _number(value)
    assert isinstance(value, int)
    if len(str(abs(value))) > MAX_NUMBER_LEN:
        raise JsonValueError("数字超出 Jackson 的长度上限")
    return value


def from_body(value: Any, depth: int = 1) -> JsonValue:
    """请求体里解析出的值（framework.web.body：数字为 int 或 Decimal）转成 Java 对象模型。depth 是这个值外层已有的
    对象、数组层数（请求体根对象的成员为 1）。"""
    return _convert(value, depth, _body_number)


def _verify_root_end(text: str, end: int, value: Any) -> None:
    """根值是数字时后面须是空白或结束（ReaderBasedJsonParser#_verifyRootSpace）；true/false/null 之后紧跟标识符字符时
    是不认识的单词。对象、数组、字符串之后的内容不再读取（FAIL_ON_TRAILING_TOKENS 关闭）。"""
    if end >= len(text):
        return
    following = text[end]
    if isinstance(value, NumberText) and following not in _SPACES:
        raise JsonValueError("根值数字之后不是空白")
    if (value is None or isinstance(value, bool)) and (following.isalnum() or following in "_$"):
        raise JsonValueError("不认识的 JSON 单词")


def parse_first(text: str, *, keep_number_text: bool = False) -> Any:
    """读取文本里的第一个根值（之后的内容忽略），没有内容时报错。keep_number_text 为真时数字保留原文（NumberText），
    否则按 Java 对象模型转换。"""
    index = 0
    while index < len(text) and text[index] in _SPACES:
        index += 1
    if index >= len(text):
        raise JsonValueError("没有 JSON 内容")
    try:
        value, end = _RAW_DECODER.raw_decode(text, index)
    except (ValueError, RecursionError) as error:
        raise JsonValueError("JSON 格式不正确") from error
    _verify_root_end(text, end, value)
    if keep_number_text:
        return value
    return _convert(value, 0, _body_number)


def write_json(value: JsonValue) -> str:
    """yudao ObjectMapper 写出 Java 对象模型时的紧凑 JSON。"""
    parts: list[str] = []
    _write_json(value, parts)
    return "".join(parts)


def _write_json(value: JsonValue, parts: list[str]) -> None:
    if value is None:
        parts.append("null")
    elif isinstance(value, bool):
        parts.append("true" if value else "false")
    elif isinstance(value, str):
        parts.append(quote_json(value))
    elif isinstance(value, int):
        is_long = _INT64[0] <= value <= _INT64[1]
        if is_long and not -_MAX_SAFE_INTEGER < value < _MAX_SAFE_INTEGER:
            parts.append(quote_json(str(value)))
        else:
            parts.append(str(value))
    elif isinstance(value, float):
        text = double_text(value)
        parts.append(text if math.isfinite(value) else quote_json(text))
    elif isinstance(value, dict):
        parts.append("{")
        for index, (key, item) in enumerate(value.items()):
            if index:
                parts.append(",")
            parts.append(quote_json(key))
            parts.append(":")
            _write_json(item, parts)
        parts.append("}")
    else:
        parts.append("[")
        for index, item in enumerate(value):
            if index:
                parts.append(",")
            _write_json(item, parts)
        parts.append("]")


def object_string(value: JsonValue) -> str:
    """`String.valueOf(Object)`：null 为 "null"，Map 按 AbstractMap#toString，List 按 AbstractCollection#toString。"""
    parts: list[str] = []
    _write_text(value, parts)
    return "".join(parts)


def _write_text(value: JsonValue, parts: list[str]) -> None:
    if value is None:
        parts.append("null")
    elif isinstance(value, bool):
        parts.append("true" if value else "false")
    elif isinstance(value, str):
        parts.append(value)
    elif isinstance(value, int):
        parts.append(str(value))
    elif isinstance(value, float):
        parts.append(double_text(value))
    elif isinstance(value, dict):
        parts.append("{")
        for index, (key, item) in enumerate(value.items()):
            if index:
                parts.append(", ")
            parts.append(key)
            parts.append("=")
            _write_text(item, parts)
        parts.append("}")
    else:
        parts.append("[")
        for index, item in enumerate(value):
            if index:
                parts.append(", ")
            _write_text(item, parts)
        parts.append("]")
