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
  「请求参数类型错误」；根值不是对象：按 Jackson 读到的第一个记号（见 _root_error）；JSON 语法错误按系统异常。
  成员值以 `[`、`{` 开始而字段不收这种容器时，在起始记号上即报「请求参数类型错误:字段」（见 _container_mismatch）。
- LocalDateTime 字段（yudao TimestampLocalDateTimeDeserializer，规则同 Go `assignDateTime`）：取 JSON 值的文本，
  空白为 null；整数串按毫秒时间戳；含 T 按 ISO-8601（可带偏移）；其余按常见日期格式（Hutool DateUtil.parse 的
  子集）；无法解析时按系统异常。结果为服务时区的带时区时间。
- List<String> 字段：只接受 JSON 数组，成员按 String 规则转换；NULLABLE_STRING_LIST 保留 null 成员，STRING_LIST
  遇到 null 成员按系统异常处理。
- Map<String, Object> 字段：只接受 JSON 对象，空白字符串与其它值的文案见 convert_map。
- LocalDate、LocalTime 字段（芋道配置的 jsr310 LocalDateDeserializer、LocalTimeDeserializer，Jackson 2.21.4 实跑见
  convert_local_date、convert_local_time）。
- BigDecimal 字段（Jackson BigDecimalDeserializer，实跑见 convert_decimal）：在绑定时转成 Decimal，空白与 "null" 为
  null，之后的 @NotNull 校验看到的是转换后的值。
"""

from __future__ import annotations

import enum
import functools
import json
import math
import re
import unicodedata
import zoneinfo
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from decimal import Decimal
from typing import Any

from app.framework.common.exception import BAD_REQUEST, ServiceException, type_mismatch
from app.framework.common.util.number import round_float32
from app.framework.common.util.text import is_blank, is_java_identifier_part, trim_control

MAX_BODY_BYTES = 32 * 1024 * 1024
_JSON_WHITESPACE = " \t\n\r"
_INT_RANGE = (-(2**31), 2**31 - 1)
_LONG_RANGE = (-(2**63), 2**63 - 1)
# Jackson ParserBase#getShortValue、getByteValue 与 StdDeserializer#_shortOverflow、_byteOverflow 的范围：Byte 同时接受
# 无符号写法，128～255 按 (byte) 回绕成负数
_NARROW_RANGES = {"Short": (-(2**15), 2**15 - 1), "Byte": (-128, 255)}


class FieldType(enum.Enum):
    STRING = "String"
    INTEGER = "Integer"
    LONG = "Long"
    # Short、Byte（生成代码，评审 R1-GLM-01）：见 convert_scalar
    SHORT = "Short"
    BYTE = "Byte"
    BOOLEAN = "Boolean"
    # Set<Long>、List<Long>：只接受 JSON 数组（Jackson 默认不开 ACCEPT_SINGLE_VALUE_AS_ARRAY，标量报「请求参数类型
    # 错误:字段」）；成员按 Long 规则逐个转换，路径为「字段[下标]」；null 成员（含按标量规则得到 null 的，如空串）
    # 原位保留为 None，由各接口按 Java 的结果处理
    LONG_LIST = "Collection<Long>"
    DATE_TIME = "LocalDateTime"
    LOCAL_DATE = "LocalDate"
    LOCAL_TIME = "LocalTime"
    # BigDecimal：转换成 Decimal，见 convert_decimal
    DECIMAL = "BigDecimal"
    # Double、Float（生成代码）：转换成 float（Float 舍入到单精度），见 convert_double
    DOUBLE = "Double"
    FLOAT = "Float"
    STRING_LIST = "List<String>"
    # List<String> 原样保留 null 成员（实体按 JacksonTypeHandler 存成 JSON 数组的字段，null 成员写成 null）
    NULLABLE_STRING_LIST = "List<String>（保留 null 成员）"
    # Map<String, Object>：只接受 JSON 对象（成员保持 JSON 原值，数字为 int 或 Decimal），见 convert_map
    MAP = "Map<String, Object>"
    # 嵌套的 VO 或 VO 数组：不转换，保留为 RawMember（解析后的值与原文），由接口用 decode_nested_object、
    # array_elements 逐层按同样的规则转换（类型错误的路径带上外层字段，如 `columns[1].ordinalPosition`）
    RAW = "嵌套对象"


@dataclass(frozen=True, slots=True)
class RawMember:
    """未转换的 JSON 成员：解析后的值（数字为 int 或 Decimal）与它在请求体里的原文。"""

    value: Any
    raw: str


class JsonSyntaxError(ValueError):
    """JSON 语法错误（Jackson JsonParseException），按系统异常处理。错误信息不带原文。"""


def _reject_constant(name: str) -> Any:
    raise ValueError(f"非法的 JSON 字面量 {name}")


_scanstring: Callable[[str, int, bool], tuple[str, int]] = json.decoder.scanstring  # type: ignore[attr-defined]
_DECODER = json.JSONDecoder(parse_float=Decimal, parse_constant=_reject_constant)
# Jackson 的 StringCollectionDeserializer 直接取数字原文，转成 int 或 Decimal 后会丢失负零或改写指数。
_STRING_LIST_DECODER = json.JSONDecoder(parse_int=str, parse_float=str, parse_constant=_reject_constant)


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


def decode_object(body: bytes, fields: Mapping[str, FieldType], zone: tzinfo = UTC) -> dict[str, Any]:
    """把 JSON 对象按字段类型转换，返回出现过的已知字段（null 为 None）。zone 为 LocalDateTime 字段的服务时区。"""
    return dict(iter_object(body, fields, zone))


def iter_object(body: bytes, fields: Mapping[str, FieldType], zone: tzinfo = UTC) -> Iterator[tuple[str, Any]]:
    """decode_object 的逐次出现版本：按文档顺序逐个产出已知字段（重复的字段每次出现都产出），取到哪个成员才读取、
    转换到哪里。对应 Jackson 流式反序列化：前面成员的类型错误先于后面的错误报出，后一次出现覆盖前一次（含 null）。
    嵌套的 RAW 字段由调用方在取到时立即转换，才能保持这一顺序。"""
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
    yield from _decode_items(text, fields, zone, "")


def decode_nested_object(member: RawMember, fields: Mapping[str, FieldType], zone: tzinfo, path: str) -> dict[str, Any]:
    """嵌套的 VO（Jackson BeanDeserializer）：值须是 JSON 对象，否则报「请求参数类型错误:路径」；成员按同样的规则
    转换，类型错误的路径为「路径.字段」。"""
    if not isinstance(member.value, dict):
        raise type_mismatch(path)
    return _decode_members(member.raw, fields, zone, path + ".")


def array_elements(member: RawMember, path: str) -> list[RawMember]:
    """VO 数组（Jackson CollectionDeserializer）：值须是 JSON 数组，否则报「请求参数类型错误:路径」；返回各成员的值
    与原文（成员的路径为「路径[下标]」）。"""
    if not isinstance(member.value, list):
        raise type_mismatch(path)
    text = member.raw
    elements: list[RawMember] = []
    index = _skip(text, 1)
    if index < len(text) and text[index] == "]":
        return elements
    while True:
        value, end = _value_at(text, index)
        elements.append(RawMember(value, text[index:end]))
        index = _skip(text, end)
        if index < len(text) and text[index] == ",":
            index = _skip(text, index + 1)
            continue
        return elements


def _decode_members(text: str, fields: Mapping[str, FieldType], zone: tzinfo, prefix: str) -> dict[str, Any]:
    return dict(_decode_items(text, fields, zone, prefix))


def _decode_items(text: str, fields: Mapping[str, FieldType], zone: tzinfo, prefix: str) -> Iterator[tuple[str, Any]]:
    for name, value, raw in _members(text, fields, prefix):
        field_type = fields.get(name)
        if field_type is None:
            continue
        path = prefix + name
        if field_type is FieldType.DATE_TIME:
            yield name, convert_date_time(value, raw, path, zone)
        elif field_type is FieldType.LOCAL_DATE:
            yield name, convert_local_date(value, path)
        elif field_type is FieldType.LOCAL_TIME:
            yield name, convert_local_time(value, path)
        elif field_type is FieldType.DECIMAL:
            yield name, convert_decimal(value, raw, path)
        elif field_type is FieldType.DOUBLE or field_type is FieldType.FLOAT:
            yield name, convert_double(value, raw, path, single=field_type is FieldType.FLOAT)
        elif field_type is FieldType.STRING_LIST:
            yield name, convert_string_list(value, path)
        elif field_type is FieldType.NULLABLE_STRING_LIST:
            yield name, convert_string_list(value, path, keep_null=True)
        elif field_type is FieldType.MAP:
            yield name, convert_map(value, path)
        elif field_type is FieldType.RAW:
            yield name, RawMember(value, raw)
        else:
            yield name, convert_scalar(field_type, value, raw, path)


def _skip(text: str, index: int) -> int:
    while index < len(text) and text[index] in _JSON_WHITESPACE:
        index += 1
    return index


def _value_at(text: str, index: int, decoder: json.JSONDecoder = _DECODER) -> tuple[Any, int]:
    try:
        return decoder.raw_decode(text, index)
    except (json.JSONDecodeError, ValueError, RecursionError) as error:
        raise JsonSyntaxError("JSON 请求体语法错误") from error


_ROOT_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
_ROOT_NUMBER_CHARS = re.compile(r"[0-9+\-.eE]*")
_MAX_NUMBER_LENGTH = 1000
_SCALAR_TYPES = frozenset(set(FieldType) - {FieldType.RAW, FieldType.MAP})
_STRING_LIST_TYPES = frozenset({FieldType.STRING_LIST, FieldType.NULLABLE_STRING_LIST})
_LIST_TYPES = _STRING_LIST_TYPES | {FieldType.LONG_LIST}


def _root_error(text: str, index: int) -> Exception:
    """根值不是对象时 Jackson（ReaderBasedJsonParser）读第一个记号的结果（Jackson 实跑 root_probe.tsv，规则同 Go
    `rootScalar`）：
    - 数组：在 `[` 上即报类型错误，之后的输入（含语法错误）不读；
    - null：没有请求体；true、false、数字：类型错误；字符串：类型错误，空白串（字符都 <= U+0020，
      StdDeserializer#_isBlank）按空串强制转换失败，消息为「请求参数类型错误:」；
    - 根级数字后面必须是空白或结束（_verifyRootSpace），不允许前导零，超过 1000 个字符超出 StreamReadConstraints；
      true/false/null 后面紧跟 Java 标识符字符（>= '0' 且不是 `]`、`}`）时是非法记号；这些语法错误按系统异常。"""
    first = text[index]
    if first == "[":
        return type_mismatch()
    if first == '"':
        try:
            value, _ = _scanstring(text, index + 1, True)
        except json.JSONDecodeError:
            return JsonSyntaxError("JSON 请求体语法错误")
        if all(ch <= " " for ch in value):
            return ServiceException(BAD_REQUEST.code, "请求参数类型错误:")
        return type_mismatch()
    if first == "-" or "0" <= first <= "9":
        end = _ROOT_NUMBER_CHARS.match(text, index).end()  # type: ignore[union-attr]  # 可匹配空串，总有结果
        if _ROOT_NUMBER.fullmatch(text, index, end) is None or (end < len(text) and text[end] not in _JSON_WHITESPACE):
            return JsonSyntaxError("JSON 请求体根级数字不合法")
        if end - index > _MAX_NUMBER_LENGTH:
            return JsonSyntaxError("JSON 数字长度超过 1000（Jackson StreamReadConstraints）")
        return type_mismatch()
    for literal in ("true", "false", "null"):
        if not text.startswith(literal, index):
            continue
        end = index + len(literal)
        if end < len(text) and text[end] >= "0" and text[end] not in "]}" and is_java_identifier_part(text[end]):
            return JsonSyntaxError("JSON 请求体含非法记号")
        return request_body_missing() if literal == "null" else type_mismatch()
    return JsonSyntaxError("JSON 请求体语法错误")


def _has_long_number(text: str, start: int, end: int) -> bool:
    """text[start:end]（一个合法的 JSON 值）里字符串之外有超过 1000 个字符的数字：Jackson StreamReadConstraints 默认
    maxNumberLength 1000，读到更长的数字（含未知字段里的）即失败，按系统异常（同 Go `hasLongNumber`）。"""
    in_string = escaped = False
    run = 0
    for ch in text[start:end]:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string, run = True, 0
        elif "0" <= ch <= "9" or ch in ".eE+" or (ch == "-" and run > 0):
            run += 1
            if run > _MAX_NUMBER_LENGTH:
                return True
        else:
            run = 0
    return False


def _container_mismatch(field_type: FieldType | None, start: str) -> bool:
    """值以 `[` 或 `{` 开始而字段不收这种容器时，Jackson 在起始记号上就报类型错误、不再往后读（之后的语法错误报不到）：
    标量字段不收数组与对象，集合字段不收对象。嵌套对象与 Map 字段不在这里判断（同 Go `containerMismatch`）。"""
    if field_type is None or start not in "[{" or field_type not in _SCALAR_TYPES:
        return False
    return field_type not in _LIST_TYPES or start == "{"


def _members(text: str, fields: Mapping[str, FieldType], prefix: str) -> Iterator[tuple[str, Any, str]]:
    index = _skip(text, 0)
    if text[index] != "{":
        # 嵌套对象由 decode_nested_object 先确认是 JSON 对象，这里只有根值
        raise type_mismatch(prefix.removesuffix(".")) if prefix else _root_error(text, index)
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
        field_type = fields.get(name)
        decoder = _STRING_LIST_DECODER if field_type in _STRING_LIST_TYPES else _DECODER
        try:
            value, end = _value_at(text, index, decoder)
        except JsonSyntaxError:
            if _container_mismatch(field_type, text[index]):
                raise type_mismatch(prefix + name) from None
            raise
        if end - index > _MAX_NUMBER_LENGTH and _has_long_number(text, index, end):
            # 日志只记字段路径，不带原值
            raise JsonSyntaxError(f"字段 {prefix + name} 的 JSON 数字长度超过 1000（Jackson StreamReadConstraints）")
        yield name, value, text[index:end]
        index = _skip(text, end)
        if index < len(text) and text[index] == ",":
            index = _skip(text, index + 1)
            continue
        if index < len(text) and text[index] == "}":
            return
        raise JsonSyntaxError("JSON 请求体语法错误")


def convert_scalar(field_type: FieldType, value: Any, raw: str, path: str) -> Any:
    """按 Jackson 默认规则把一个 JSON 值转换成目标 Java 类型；得到 null 时返回 None。"""
    if value is None:
        return None
    if field_type is FieldType.LONG_LIST:
        if not isinstance(value, list):
            # CollectionDeserializer：空串、空白串的强制转换为 Fail 时落到 handleNonArray，报字段路径
            raise type_mismatch(path)
        return [convert_scalar(FieldType.LONG, item, "", f"{path}[{index}]") for index, item in enumerate(value)]
    if field_type is FieldType.STRING:
        if isinstance(value, str):
            return value
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, int | Decimal):
            return raw
        raise type_mismatch(path)
    if field_type is FieldType.SHORT or field_type is FieldType.BYTE:
        return _convert_narrow(field_type, value, raw, path)
    if field_type in (FieldType.INTEGER, FieldType.LONG):
        low, high = _INT_RANGE if field_type is FieldType.INTEGER else _LONG_RANGE
        if isinstance(value, bool):
            raise type_mismatch(path)
        if isinstance(value, int):
            if not low <= value <= high:
                raise ValueError(f"字段 {path} 的数值超出 {field_type.value} 范围")
            return value
        if isinstance(value, Decimal):
            # ParserBase#convertNumberToInt/Long：浮点字面量先按 double 解析，超出 (double) MIN/MAX 才报越界，
            # 再强转（向零截断，(long) 2^63 饱和成 Long.MAX_VALUE）；如 -9223372036854775809.0 舍入成 Long.MIN_VALUE
            number = float(value)
            if not float(low) <= number <= float(high):
                raise ValueError(f"字段 {path} 的数值超出 {field_type.value} 范围")
            return min(int(number), high)
        if isinstance(value, str):
            text = trim_control(value)
            if text in ("", "null"):
                return None
            parsed = parse_decimal_int(text, low, high)
            if parsed is None:
                raise type_mismatch(text)
            return parsed
        raise type_mismatch(path)
    if field_type is FieldType.BOOLEAN:
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            return value != 0
        if isinstance(value, str):
            text = trim_control(value)
            if text in ("", "null"):
                return None
            if text in ("true", "True", "TRUE"):
                return True
            if text in ("false", "False", "FALSE"):
                return False
            raise type_mismatch(text)
        raise type_mismatch(path)
    raise TypeError(f"不支持的字段类型 {field_type}")


def _convert_narrow(field_type: FieldType, value: Any, raw: str, path: str) -> int | None:
    """Jackson NumberDeserializers 的 ShortDeserializer、ByteDeserializer：JSON 数字先按 int 取值（小数向零截断，超出
    int 同 Integer），再查窄类型范围，越界与 Integer 的 JSON 数字越界同类（InputCoercionException）；字符串 trim 后
    空串、`null` 得到 null，其余按 NumberInput.parseInt，不是整数或越界报「请求参数类型错误:原文」（InvalidFormat）。
    Byte 接受 -128～255，128～255 按 (byte) 回绕。"""
    low, high = _NARROW_RANGES[field_type.value]
    if isinstance(value, str):
        text = trim_control(value)
        if text in ("", "null"):
            return None
        parsed = parse_decimal_int(text, *_INT_RANGE)
        if parsed is None or not low <= parsed <= high:
            raise type_mismatch(text)
        number = parsed
    else:
        converted = convert_scalar(FieldType.INTEGER, value, raw, path)
        assert converted is not None
        number = converted
        if not low <= number <= high:
            raise ValueError(f"字段 {path} 的数值超出 {field_type.value} 范围")
    return number - 256 if field_type is FieldType.BYTE and number > 127 else number


# Jackson 2.21.4 NumberInput#looksLikeValidNumber 的 PATTERN_FLOAT 与 PATTERN_FLOAT_TRAILING_DOT：`5.`、`.5` 可以，
# 小数点后直接接指数的 `1.e5` 不认（查询参数走 new BigDecimal，认这种写法）
_JACKSON_NUMBER = re.compile(r"[+-]?[0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?|[+-]?[0-9]+\.")
_INT_MIN, _INT_MAX = -(2**31), 2**31 - 1


def big_decimal_range_error(text: str) -> str | None:
    """`new BigDecimal(text)`（JDK 17）对指数与小数位数的限制（text 已是十进制写法）：指数去掉前导零后超过 10 位、
    超出 int，或小数位数减去指数超出 int 时 NumberFormatException 的文案；在范围内为 None。
    实跑见 python/AGENTS.md 第 13 节。"""
    mantissa, _, exponent = text.replace("E", "e").partition("e")
    if not exponent:
        return None
    if len(exponent.lstrip("+-").lstrip("0")) > 10:
        return "Too many nonzero exponent digits."
    value = int(exponent)
    if not _INT_MIN <= value <= _INT_MAX:
        return "Exponent overflow."
    if not _INT_MIN <= len(mantissa.partition(".")[2]) - value <= _INT_MAX:
        return "Scale out of range."
    return None


def convert_decimal(value: Any, raw: str, path: str) -> Decimal | None:
    """Jackson BigDecimalDeserializer（corretto 17.0.17 + Jackson 2.21.4 经 MockMvc 实跑，
    `tests/framework/fixtures/decimal_notnull_java_probe.tsv`）：JSON 数字按原文（`1.50` 保留末尾零）；字符串按
    String#trim 后为空或为 `null`（区分大小写）得到 null，其余先过 looksLikeValidNumber（只认 ASCII 数字，不接受
    NaN、Infinity、下划线、十六进制、`1.5d` 与 `1.e5`），再按 `new BigDecimal` 的指数与小数位数范围，失败报「请求参数
    类型错误:去空白后的原值」；布尔、对象、数组报「请求参数类型错误:字段」。两类越界的分类不同：字符串里的指数越界
    是类型错误（400），JSON 数字的指数越界是系统异常（500）。Double、Float 见 convert_double。"""
    if value is None:
        return None
    if isinstance(value, bool):
        raise type_mismatch(path)
    if isinstance(value, int | Decimal):
        # JSON 数字的指数越界：Jackson 抛 JsonMappingException（不是 InvalidFormatException），按系统异常
        reason = big_decimal_range_error(raw)
        if reason is not None:
            raise ValueError(f'Value "{raw}" can not be deserialized as `java.math.BigDecimal`, reason: {reason}')
        return Decimal(raw)
    if isinstance(value, str):
        text = trim_control(value)
        if text in ("", "null"):
            return None
        if _JACKSON_NUMBER.fullmatch(text) is None or big_decimal_range_error(text) is not None:
            raise type_mismatch(text)
        return Decimal(text)
    raise type_mismatch(path)


# Jackson NumberDeserializers 的 _checkDoubleSpecialValue、_checkFloatSpecialValue（区分大小写）
_JACKSON_SPECIAL = {"NaN": math.nan, "Infinity": math.inf, "INF": math.inf, "-Infinity": -math.inf, "-INF": -math.inf}


def convert_double(value: Any, raw: str, path: str, *, single: bool) -> float | None:
    """Jackson DoubleDeserializer、FloatDeserializer（同上 MockMvc 实跑的 `rate`、`ratio` 两列）：
    JSON 数字按原文读成 double（Float 从十进制直接舍入到单精度），超出范围不报错：上溢为 Infinity、下溢为 0.0（如
    `1e400`、`1e2147483648`、Float 的 `3.4028236e38`）；字符串按 String#trim，空串与 `null` 为 null，`NaN`、
    `Infinity`、`INF` 与带负号的两种按特殊值，其余须过 looksLikeValidNumber（`1.5d`、`0x1p3`、`1.e5` 报「请求参数
    类型错误:去空白后的原值」），再同样读成 double 或 float；布尔、对象、数组报「请求参数类型错误:字段」。
    不是有限数的值能否写库看数据库（`app.framework.db.JavaDouble`）。"""
    if value is None:
        return None
    if isinstance(value, bool):
        raise type_mismatch(path)
    if isinstance(value, int):
        # 整数记号先读成整数再转换（ParserBase#convertNumberToDouble/Float），`-0` 得到 0.0（同上实跑）；按十进制
        # 文本转换，超出 double 的大整数为 Infinity（BigInteger#doubleValue），不抛 OverflowError
        text = str(value)
    elif isinstance(value, Decimal):
        text = raw
    elif isinstance(value, str):
        text = trim_control(value)
        if text in ("", "null"):
            return None
        special = _JACKSON_SPECIAL.get(text)
        if special is not None:
            return special
        if _JACKSON_NUMBER.fullmatch(text) is None:
            raise type_mismatch(text)
    else:
        raise type_mismatch(path)
    return round_float32(text) if single else float(text)


def _string_list_mismatch(value: Any, path: str) -> ServiceException:
    """List<String> 收到非数组（Jackson 2.21.4 StringCollectionDeserializer#handleNonArray →
    StdDeserializer#_deserializeFromString）：空串与空白串（字符都 <= U+0020）的强制转换为 Fail，
    _deserializeFromEmptyString 以空串为原值报 InvalidFormatException（「请求参数类型错误:」，公共 E2E
    redirectUris 经 Java 实跑）；其它报「请求参数类型错误:字段」。Set<Long> 走 CollectionDeserializer，空串落到
    handleNonArray 报字段路径，见 convert_scalar。"""
    if isinstance(value, str) and all(ch <= " " for ch in value):
        return ServiceException(BAD_REQUEST.code, "请求参数类型错误:")
    return type_mismatch(path)


def convert_string_list(value: Any, path: str, *, keep_null: bool = False) -> list[Any] | None:
    """List<String>：Jackson StringCollectionDeserializer，成员为数字时取原文、布尔取文本。null 成员在 keep_null 时
    原位保留为 None，否则报错（按系统异常，用于不保存 null 成员的字段）。"""
    if value is None:
        return None
    if not isinstance(value, list):
        raise _string_list_mismatch(value, path)
    result: list[str | None] = []
    for index, item in enumerate(value):
        if item is None:
            if keep_null:
                result.append(None)
                continue
            raise ValueError(f"集合字段 {path} 含 null 成员（不保存 null 成员）")
        if isinstance(item, bool):
            result.append("true" if item else "false")
        elif isinstance(item, str):
            result.append(item)
        else:
            raise type_mismatch(f"{path}[{index}]")
    return result


def convert_map(value: Any, path: str) -> dict[str, Any] | None:
    """Map<String, Object>（Jackson 2.21.4 MapDeserializer，规则与 Go 参照 `mapMismatch` 相同，那里有实跑）：null 为
    null，对象原样（同名成员最后一个生效）；只含不大于 U+0020 字符的字符串（含空串）按空串强制转换失败，报「请求参数
    类型错误:」；其它字符串、数字、布尔、数组报「请求参数类型错误:字段」。"""
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and all(ch <= " " for ch in value):
        raise ServiceException(BAD_REQUEST.code, "请求参数类型错误:")
    raise type_mismatch(path)


_TIMESTAMP = re.compile(r"-?[0-9]+")
# DateTimeFormatter.ISO_DATE_TIME：ISO_LOCAL_DATE_TIME 在 parseCaseInsensitive 下（分隔符 T、偏移 Z 不区分大小写），
# 可选偏移 `+HH:MM:ss`（秒可省），偏移之后可选的 `[区域名]`（parseCaseSensitive，区分大小写）
_ISO_DATE_TIME = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})[Tt]([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]{0,9}))?)?"
    r"(?:([Zz]|[+-][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)(?:\[([^\]]*)\])?)?"
)
_MAX_OFFSET_SECONDS = 18 * 3600  # ZoneOffset 的范围 ±18:00
_DATE_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def convert_date_time(value: Any, raw: str, path: str, zone: tzinfo) -> datetime | None:
    """yudao TimestampLocalDateTimeDeserializer：JsonParser#getText 的文本，StrUtil.isBlank 为 null，String#trim 后
    依次按毫秒时间戳（LocalDateTimeUtil.of 按服务时区）、ISO-8601、常见日期格式解析。失败按系统异常（错误信息只带
    字段路径，不带原值）。"""
    if value is None:
        return None
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, str):
        text = value
    elif isinstance(value, int | Decimal):
        text = raw
    else:
        raise ValueError(f"字段 {path} 的日期时间不是标量")
    if is_blank(text):
        return None
    text = trim_control(text)
    if _TIMESTAMP.fullmatch(text):
        millis = int(text)
        if not -(2**63) <= millis < 2**63:
            raise ValueError(f"字段 {path} 的毫秒时间戳超出 Long 范围")
        try:
            return (_EPOCH + timedelta(milliseconds=millis)).astimezone(zone)
        except OverflowError as error:
            raise ValueError(f"字段 {path} 的毫秒时间戳超出日期范围") from error
    parsed = _parse_text_date_time(text, zone)
    if parsed is None:
        raise ValueError(f"字段 {path} 的日期时间无法解析")
    return parsed


_LOCAL_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_LOCAL_TIME = re.compile(r"([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]{0,9}))?)?")
# String#trim 去掉的字符：不大于 U+0020
_JAVA_TRIM = "".join(chr(code) for code in range(0x21))


def _local_date(text: str) -> date | None:
    """ISO_LOCAL_DATE。日期不存在（2 月 30 日）与格式不符一样按 None（Java 都是 DateTimeParseException）。"""
    match = _LOCAL_DATE.fullmatch(text)
    if match is None:
        return None
    try:
        return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None


def _local_time(text: str) -> time | None:
    """ISO_LOCAL_TIME（`HH:mm[:ss[.fffffffff]]`），纳秒截到微秒。"""
    match = _LOCAL_TIME.fullmatch(text)
    if match is None:
        return None
    hour, minute, second = int(match[1]), int(match[2]), int(match[3] or 0)
    if hour > 23 or minute > 59 or second > 59:
        return None
    return time(hour, minute, second, int((match[4] or "").ljust(9, "0")[:6]))


def _int_array(value: list[Any], path: str, sizes: tuple[int, ...]) -> list[int]:
    if len(value) not in sizes or not all(isinstance(item, int) and not isinstance(item, bool) for item in value):
        raise type_mismatch(path)
    return list(value)


def convert_local_date(value: Any, path: str) -> date | None:
    """jsr310 LocalDateDeserializer（芋道配置，Jackson 2.21.4 实跑 `output/.../r12/java/type-probe.tsv`）：

    - 字符串按 String#trim，空串为 null；第 11 个字符是 T 时按 ISO 日期时间取日期（以 Z 结尾时按 UTC 的时刻），否则
      按 ISO `yyyy-MM-dd`；不符合时 InvalidFormatException，报「请求参数类型错误:原值」；
    - `[年, 月, 日]` 数组；JSON 整数按 epoch 天数（宽松模式）；日期不存在或超出范围是 DateTimeException（系统异常，
      Python 只能表示 1–9999 年）；
    - 布尔、小数、对象、长度不对的数组是 MismatchedInputException，报「请求参数类型错误:字段」。
    """
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip(_JAVA_TRIM)
        if text == "":
            return None
        if len(text) > 10 and text[10] == "T":
            day = _local_date(text[:10])
            clock = text[11:-1] if text.endswith("Z") else text[11:]
            if day is not None and _local_time(clock) is not None:
                return day
            raise type_mismatch(text)
        parsed = _local_date(text)
        if parsed is None:
            raise type_mismatch(text)
        return parsed
    if isinstance(value, bool):
        raise type_mismatch(path)
    if isinstance(value, int):
        try:
            return date(1970, 1, 1) + timedelta(days=value)
        except OverflowError as error:
            raise ValueError(f"字段 {path} 的 epoch 天数超出日期范围") from error
    if isinstance(value, list):
        year, month, day_of_month = _int_array(value, path, (3,))
        try:
            return date(year, month, day_of_month)
        except ValueError as error:
            raise ValueError(f"字段 {path} 的日期不存在") from error
    raise type_mismatch(path)


def convert_local_time(value: Any, path: str) -> time | None:
    """jsr310 LocalTimeDeserializer（同上实跑）：字符串按 String#trim，空串为 null，含 T 时按 ISO 日期时间取时间，否则按
    ISO `HH:mm[:ss[.fffffffff]]`，不符合报「请求参数类型错误:原值」；`[时, 分]`、`[时, 分, 秒]`、`[时, 分, 秒, 纳秒]`
    数组（取值越界是 DateTimeException，系统异常）；整数、小数、布尔、对象报「请求参数类型错误:字段」。纳秒截到微秒。"""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip(_JAVA_TRIM)
        if text == "":
            return None
        if "T" in text:
            day, _, clock = text.partition("T")
            parsed = _local_time(clock) if _local_date(day) is not None else None
        else:
            parsed = _local_time(text)
        if parsed is None:
            raise type_mismatch(text)
        return parsed
    if isinstance(value, list):
        parts = _int_array(value, path, (2, 3, 4))
        hour, minute, second, nano = [*parts, 0, 0][:4]
        if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59 and 0 <= nano <= 999_999_999):
            raise ValueError(f"字段 {path} 的时间取值越界")
        return time(hour, minute, second, nano // 1000)
    raise type_mismatch(path)


def _parse_text_date_time(text: str, zone: tzinfo) -> datetime | None:
    """含大写 T 时按 `ISO_DATE_TIME`（秒与小数可省，小数点后 0 到 9 位，可带 Z 或 ±HH:MM 偏移，带偏移时按时刻换到
    服务时区）。Java 的 LocalDateTime 保留纳秒，写库时 Connector/J 9.7.0 与 pgjdbc 42.7.14 四舍五入到微秒（第 7 位
    ≥5 进位，可进到下一秒、下一天；固定 Java 经真实 HTTP 与 JDBC 两库实测，见 python/AGENTS.md 第 13 节），这里在
    绑定时同样舍入（同查询参数的 `params._date_time`）。
    9999-12-31T23:59:59.9999995 这样进位到 10000 年的值按系统异常（返回 None）：固定 Java 两库实测，Connector/J
    写 `+10000-01-01 00:00:00`，MySQL 报 22001（系统异常、不写库）；pgjdbc 写入 PostgreSQL 成功、存成
    +10000-01-01T00:00，Python datetime 表示不了，这里不截成 .999999 静默改值（第 13 节已知差异）。"""
    if "T" in text:
        match = _ISO_DATE_TIME.fullmatch(text)
        if match is None:
            return None
        year, month, day, hour, minute = (int(match.group(index)) for index in range(1, 6))
        second, offset, region = int(match.group(6) or 0), match.group(8), match.group(9)
        micros, rest = divmod(int((match.group(7) or "").ljust(9, "0")), 1000)
        try:
            parsed = datetime(year, month, day, hour, minute, second, micros)
            if offset is None:
                local = parsed.replace(tzinfo=zone)
            else:
                fixed = _offset_of(offset)
                if fixed is None:
                    return None
                zoned = _zoned(parsed, fixed, region)
                if zoned is None:
                    return None
                local = zoned.astimezone(zone)
            # Java 先换到服务时区的 LocalDateTime（保留纳秒），写库时才舍入：这里同样先换算、再按微秒舍入
            # （评审 R1-NEON-03；舍入到 10000 年时 OverflowError，按系统异常）
            if rest >= 500:
                local += timedelta(microseconds=1)
            return local
        except (ValueError, OverflowError):
            return None
    for layout in _DATE_FORMATS:
        try:
            return datetime.strptime(text, layout).replace(tzinfo=zone)
        except ValueError:
            continue
    return None


def _offset_of(text: str) -> timezone | None:
    """ZoneOffset：`Z`（不区分大小写）或 `±HH:MM[:SS]`，分、秒不超过 59，总量不超过 ±18:00，否则解析失败。"""
    if text in ("Z", "z"):
        return UTC
    sign = -1 if text[0] == "-" else 1
    parts = [int(part) for part in text[1:].split(":")]
    hours, minutes, seconds = parts[0], parts[1], parts[2] if len(parts) > 2 else 0
    total = hours * 3600 + minutes * 60 + seconds
    if hours > 18 or minutes > 59 or seconds > 59 or total > _MAX_OFFSET_SECONDS:
        return None
    return timezone(timedelta(seconds=sign * total))


@functools.cache
def _region_ids() -> frozenset[str]:
    """区域名按 tz 数据库的名字区分大小写匹配（macOS 的文件系统不区分大小写，不直接用 ZoneInfo 判定）。"""
    return frozenset(zoneinfo.available_timezones())


def _zoned(local: datetime, offset: timezone, region: str | None) -> datetime | None:
    """ZonedDateTime 的解析结果：没有区域名时按偏移；有区域名时偏移对该地的墙上时间有效则用它，否则用该地的偏移
    （ZonedDateTime.ofLocal 的首选偏移）。区域名不认识时解析失败。"""
    if region is None:
        return local.replace(tzinfo=offset)
    if region not in _region_ids():
        return None
    place = zoneinfo.ZoneInfo(region)
    for fold in (0, 1):
        candidate = local.replace(tzinfo=place, fold=fold)
        if candidate.utcoffset() == offset.utcoffset(None):
            return candidate
    return local.replace(tzinfo=place)


def parse_decimal_int(text: str, low: int, high: int) -> int | None:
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
