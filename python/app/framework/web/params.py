"""`@RequestParam` 与 GET 查询对象（`@ModelAttribute` 数据绑定）的类型转换，对应 Spring 6.2 的转换规则：

- 数字：`NumberUtils.parseNumber` 去掉全部空白（`StringUtils.trimAllWhitespace`），`0x`/`0X`/`#`（可带 `-`）按十六进制，
  其余按 `Long.parseLong` / `Integer.parseInt`；去空白后为空得到 null；
- `@RequestParam` 转换失败为 MethodArgumentTypeMismatchException（「请求参数类型错误:Method parameter ...」），
  查询对象字段转换失败为 BindException（「请求参数不正确:Failed to convert property value ...」）；
- 查询对象的多个字段转换失败时按参数名排序取第一个（ServletRequestParameterPropertyValues 用 TreeMap），
  没有转换错误时才执行 `@Valid` 校验。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from typing import Any

from starlette.requests import Request

from app.framework.common.exception import ServiceException, invalid_param, missing_param, type_mismatch
from app.framework.common.pojo import PageParam
from app.framework.common.util.number import parse_float
from app.framework.common.util.text import has_text, remove_whitespace, trim_control, utf16_length
from app.framework.web.body import big_decimal_range_error
from app.framework.web.request import Params

INT8_RANGE = (-128, 127)
INT16_RANGE = (-(2**15), 2**15 - 1)
INT32_RANGE = (-(2**31), 2**31 - 1)
INT64_RANGE = (-(2**63), 2**63 - 1)
_HEX_PREFIXES = ("0x", "0X", "#")
# 全角拉丁字母 Ａ-Ｆ、ａ-ｆ（Character.digit 按 radix 16 认作 10-15）
_FULLWIDTH_HEX = {chr(0xFF21 + i): 10 + i for i in range(6)} | {chr(0xFF41 + i): 10 + i for i in range(6)}


def _digit(ch: str, radix: int) -> int | None:
    """Character.digit：Unicode 十进制数字（BMP）与拉丁字母（含全角）。"""
    if ord(ch) <= 0xFFFF and ch.isdecimal():
        return unicodedata.decimal(ch)
    if radix == 16:
        if ch in "abcdef" or ch in "ABCDEF":
            return int(ch, 16)
        return _FULLWIDTH_HEX.get(ch)
    return None


def _parse_radix(text: str, radix: int, low: int, high: int) -> int | None:
    """Long.parseLong(text, radix)：可带一个正负号，逐位检查越界。"""
    if not text:
        return None
    negative = text[0] == "-"
    digits = text[1:] if text[0] in "+-" else text
    if not digits:
        return None
    limit = -low if negative else high
    total = 0
    for ch in digits:
        digit = _digit(ch, radix)
        if digit is None or digit >= radix:
            return None
        total = total * radix + digit
        if total > limit:
            return None
    return -total if negative else total


def parse_number(text: str, low: int, high: int) -> int | None:
    """NumberUtils.parseNumber 的整数部分（text 已去掉全部空白）：十六进制前缀走 decode，其余按十进制。"""
    negative = text.startswith("-")
    body = text[1:] if negative else text
    for prefix in _HEX_PREFIXES:
        if body.startswith(prefix):
            digits = body[len(prefix) :]
            if not digits or digits[0] in "+-":
                return None
            return _parse_radix(("-" if negative else "") + digits, 16, low, high)
    return _parse_radix(text, 10, low, high)


def number_error(text: str) -> str:
    """NumberUtils.parseNumber 失败时 NumberFormatException 的消息。"""
    negative = text.startswith("-")
    body = text[1:] if negative else text
    for prefix in _HEX_PREFIXES:
        if body.startswith(prefix):
            digits = body[len(prefix) :]
            if digits.startswith(("-", "+")):
                return "Sign character in wrong position"
            return f'For input string: "{"-" if negative else ""}{digits}" under radix 16'
    return f'For input string: "{text}"'


def param_mismatch(name: str, source_type: str, required_type: str, detail: str) -> ServiceException:
    """MethodArgumentTypeMismatchException。"""
    return type_mismatch(
        f"Method parameter '{name}': Failed to convert value of type '{source_type}' "
        f"to required type '{required_type}'; {detail}"
    )


def property_mismatch(
    name: str, java_type: str, value: str, source: str = "java.lang.String", detail: str | None = None
) -> ServiceException:
    """查询对象字段的 TypeMismatchException（BindException 的默认文案）；detail 为 NumberFormatException 的消息，缺省
    为 `For input string: "值"`。"""
    return invalid_param(
        f"Failed to convert property value of type '{source}' to required type '{java_type}' "
        f"for property '{name}'; " + (detail if detail is not None else f'For input string: "{value}"')
    )


def _is_hex_number(text: str) -> bool:
    """Spring NumberUtils#isHexNumber。"""
    index = 1 if text.startswith("-") else 0
    return text.startswith(_HEX_PREFIXES, index)


def parse_narrow(text: str, low: int, high: int) -> tuple[int | None, str]:
    """NumberUtils.parseNumber 对 Short、Byte（text 已去掉全部空白）：十六进制写法走 Short.decode / Byte.decode，其余
    走 Short.valueOf / Byte.valueOf，两者都先按 int 解析再查范围。返回 (值, 失败时 NumberFormatException 的消息)。"""
    if _is_hex_number(text):
        value = parse_number(text, *INT32_RANGE)
        if value is None:
            return None, number_error(text)
        if not low <= value <= high:
            return None, f"Value {value} out of range from input {text}"
        return value, ""
    value = _parse_radix(text, 10, *INT32_RANGE)
    if value is None:
        return None, f'For input string: "{text}"'
    if not low <= value <= high:
        return None, f'Value out of range. Value:"{text}" Radix:10'
    return value, ""


def _convert_number(params: Params, name: str, bounds: tuple[int, int], java_type: str) -> int | None:
    """`@RequestParam(required = false) Long/Integer`：取第一个值；第一个失败时 Spring 回退为把 `String[]` 用 `,`
    连接后整体转换，文案按连接后的值。"""
    values = params.all(name)
    if not values:
        return None
    trimmed = remove_whitespace(values[0])
    if not trimmed:
        return None
    value = parse_number(trimmed, *bounds)
    if value is not None:
        return value
    if len(values) == 1:
        raise param_mismatch(name, "java.lang.String", java_type, number_error(trimmed))
    raise param_mismatch(name, "java.lang.String[]", java_type, number_error(remove_whitespace(",".join(values))))


def optional_long(params: Params, name: str) -> int | None:
    return _convert_number(params, name, INT64_RANGE, "java.lang.Long")


def required_long(params: Params, name: str) -> int:
    """`@RequestParam("name") Long`：缺参或去空白后为空报「请求参数缺失:name」。"""
    value = optional_long(params, name)
    if value is None:
        raise missing_param(name)
    return value


def optional_bool(params: Params, name: str) -> bool | None:
    """`@RequestParam(required = false) Boolean`：取第一个值，StringToBooleanConverter 按 String#trim、小写后认
    true/on/yes/1、false/off/no/0，空为 null；失败时回退到 CustomBooleanEditor 的文案（原值不去空白，多个值用 `,`
    连接），同 Go 参照 `Params.OptionalBool`。"""
    values = params.all(name)
    if not values:
        return None
    text = trim_control(values[0]).lower()
    if text == "":
        return None
    if text in _TRUE_VALUES:
        return True
    if text in _FALSE_VALUES:
        return False
    source = "java.lang.String" if len(values) == 1 else "java.lang.String[]"
    raise param_mismatch(name, source, "java.lang.Boolean", f"Invalid boolean value [{','.join(values)}]")


def required_int(params: Params, name: str) -> int:
    value = _convert_number(params, name, INT32_RANGE, "java.lang.Integer")
    if value is None:
        raise missing_param(name)
    return value


def default_int(params: Params, name: str, default: int) -> int:
    """`@RequestParam(name = "name", defaultValue = "默认值") Integer name`（Spring 6.2.19 实跑，同 Go 参照
    `Params.DefaultInt`）：转换得到 null 时套用默认值。

    - 缺参，或只有一个值且去掉全部空白后为空：默认值（转换服务失败后回退到 CustomNumberEditor，空白按 null）；
    - 多个值：第一个值是字面空串时默认值；第一个值能转换时取它、忽略其余；第一个值只有空白或转换失败时，按逗号拼接
      后的整串转换，报 `String[]` 类型错误；
    - 单个值转换失败同 required_int。
    """
    values = params.all(name)
    if not values or (len(values) == 1 and not remove_whitespace(values[0])) or (len(values) > 1 and not values[0]):
        return default
    if len(values) > 1 and not remove_whitespace(values[0]):
        detail = number_error(remove_whitespace(",".join(values)))
        raise param_mismatch(name, "java.lang.String[]", "java.lang.Integer", detail)
    value = _convert_number(params, name, INT32_RANGE, "java.lang.Integer")
    assert value is not None
    return value


@dataclass(frozen=True, slots=True)
class LongList:
    """`@RequestParam List<Long>` 的转换结果。去空白后为空的段是 null 成员，各接口在 Java 里对 null 成员的结果不同，
    由调用方按接口处理。"""

    values: tuple[int, ...]
    # 第一个 null 成员之前的非 null 成员个数；没有 null 成员时为 -1
    null_at: int = -1

    @property
    def has_null(self) -> bool:
        return self.null_at >= 0

    @property
    def empty(self) -> bool:
        """单个空串（`ids=`）：没有任何成员，也没有 null 成员。"""
        return not self.values and self.null_at < 0

    def before_null(self) -> tuple[int, ...]:
        return self.values if self.null_at < 0 else self.values[: self.null_at]


def required_long_list(params: Params, name: str) -> LongList:
    """`@RequestParam("ids") List<Long>`：单个值按 `,` 拆分（空串为空集合），多个值逐个转换。转换失败时单个值报整个值
    （去掉全部空白），多个值报失败的那一个。"""
    values = params.all(name)
    if not values:
        raise missing_param(name)
    if len(values) == 1:
        parts = [] if values[0] == "" else values[0].split(",")
        source_type = "java.lang.String"
    else:
        parts, source_type = values, "java.lang.String[]"
    result: list[int] = []
    null_at = -1
    for part in parts:
        trimmed = remove_whitespace(part)
        if not trimmed:
            if null_at < 0:
                null_at = len(result)
            continue
        value = parse_number(trimmed, *INT64_RANGE)
        if value is None:
            failed = values[0] if len(values) == 1 else part
            raise param_mismatch(name, source_type, "java.util.List", number_error(remove_whitespace(failed)))
        result.append(value)
    return LongList(tuple(result), null_at)


_DATE_TIME = re.compile(r"(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})", re.ASCII)
# ISO_LOCAL_TIME 的小数部分为 appendFraction(NANO_OF_SECOND, 0, 9, true)：小数点后可以没有数字（Spring 6.2.19 实跑）
_ISO_DATE_TIME = re.compile(r"(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{0,9}))?)?", re.ASCII)


def _date_time(match: re.Match[str], fraction: str, zone: tzinfo) -> datetime | None:
    """按匹配的年月日时分秒建 datetime。Java 的 LocalDateTime 保留纳秒，经 MyBatis 交给 Connector/J 9.7.0 与
    pgjdbc 42.7.14 绑定时四舍五入到微秒（第 7 位 ≥5 进位，可进到下一秒、下一天；真库实测见 python/AGENTS.md
    第 13 节），这里在解析时同样处理，与库表列比较的结果一致。进位到 10000 年时 datetime 表示不了，保留 .999999
    （Java 查询这个值没有实测；请求体写库的两库实测见 `body._parse_text_date_time`）。"""
    year, month, day, hour, minute = (int(match.group(index)) for index in range(1, 6))
    second = int(match.group(6) or 0)
    micros, rest = divmod(int(fraction.ljust(9, "0")), 1000)
    try:
        value = datetime(year, month, day, hour, minute, second, micros, tzinfo=zone)
    except ValueError:
        return None
    if rest < 500:
        return value
    try:
        return value + timedelta(microseconds=1)
    except OverflowError:
        return value


def parse_date_time(text: str, zone: tzinfo) -> datetime | None:
    """`yyyy-MM-dd HH:mm:ss`（严格），失败时回退 ISO `LocalDateTime.parse`（`yyyy-MM-ddTHH:mm[:ss[.fffffffff]]`，
    ISO_LOCAL_DATE_TIME 不区分大小写，`T` 可以写成 `t`；Spring 6.2.19 实跑见
    `tests/framework/test_pattern_date_time.py`）。
    年份只认 4 位：Java 还接受带 `+` 的 5 位以上年份，超出 datetime 的范围，按格式错误（第 13 节）。"""
    match = _DATE_TIME.fullmatch(text)
    if match is not None:
        return _date_time(match, "", zone)
    return parse_iso_date_time(text, zone)


_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})", re.ASCII)
_ISO_TIME = re.compile(r"(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{0,9}))?)?", re.ASCII)
_BIG_DECIMAL = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)


def parse_iso_date(text: str) -> date | None:
    """`LocalDate.parse`（ISO_LOCAL_DATE，`yyyy-MM-dd`，不去空白）。"""
    match = _ISO_DATE.fullmatch(text)
    if match is None:
        return None
    try:
        return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None


def parse_iso_time(text: str) -> time | None:
    """`LocalTime.parse`（ISO_LOCAL_TIME，`HH:mm[:ss[.fffffffff]]`，不去空白）；纳秒截到微秒（驱动绑定 LocalTime 时
    的取舍未实测，第 13 节）。"""
    match = _ISO_TIME.fullmatch(text)
    if match is None:
        return None
    hour, minute, second = int(match[1]), int(match[2]), int(match[3] or 0)
    if hour > 23 or minute > 59 or second > 59:
        return None
    return time(hour, minute, second, int((match[4] or "").ljust(9, "0")[:6]))


def parse_iso_date_time(text: str, zone: tzinfo) -> datetime | None:
    """`LocalDateTime.parse`（ISO_LOCAL_DATE_TIME，`yyyy-MM-ddTHH:mm[:ss[.fffffffff]]`，`T` 不区分大小写），
    按服务时区；纳秒四舍五入到微秒（见 `_date_time`）。"""
    match = _ISO_DATE_TIME.fullmatch(text)
    return None if match is None else _date_time(match, match.group(7) or "", zone)


def parse_pattern_date(text: str) -> date | None:
    """`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDate`：按模式解析后取日期，失败时回退 ISO 日期。"""
    parsed = parse_date_time(text, UTC) if " " in text else None
    return parsed.date() if parsed is not None else parse_iso_date(text)


def parse_pattern_time(text: str) -> time | None:
    """`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalTime`：按模式解析后取时间，失败时回退 ISO 时间。"""
    parsed = parse_date_time(text, UTC) if " " in text else None
    return parsed.time() if parsed is not None else parse_iso_time(text)


_NOT_DECIMAL_CHAR = 'Character {} is neither a decimal digit number, decimal point, nor "e" notation exponential mark.'


def big_decimal_error(text: str) -> str | None:
    """`new BigDecimal(text)` 的 NumberFormatException 文案（常见的几种，含指数与小数位数越界）；能解析时为 None。"""
    if _BIG_DECIMAL.fullmatch(text):
        return big_decimal_range_error(text)
    for ch in text:
        if not ("0" <= ch <= "9" or ch in ".eE+-"):
            return _NOT_DECIMAL_CHAR.format(ch)
    if text.count(".") > 1:
        return "Character array contains more than one decimal point."
    return "No digits found."


TimeRange = tuple[datetime | None, datetime | None]
DateRange = tuple[date | None, date | None]
ClockRange = tuple[time | None, time | None]
# DataBinder 默认的 autoGrowCollectionLimit
_AUTO_GROW_COLLECTION_LIMIT = 256

# 转换失败时目标类型列出字段上的全部注解（按源码顺序）。codegen pageReqVO.vm 的每个字段都有 @Schema，区间字段
# @Schema 在 @DateTimeFormat 之前；手写 VO 两种顺序都有（JobLogPageReqVO、DictTypePageReqVO 等 @DateTimeFormat 在前）
SCHEMA = "@io.swagger.v3.oas.annotations.media.Schema"
DATE_TIME_FORMAT = "@org.springframework.format.annotation.DateTimeFormat"
SCHEMA_FIRST = (SCHEMA, DATE_TIME_FORMAT)
FORMAT_FIRST = (DATE_TIME_FORMAT, SCHEMA)

# WebDataBinder#doBind 给整个字段赋值的来源，同时是错误的先后组：原参数按名字排序（ServletRequestParameter-
# PropertyValues 用 TreeMap）；checkFieldDefaults（`!name`）、checkFieldMarkers（`_name`）、adaptEmptyArrayIndices
# （`name[]`）依次把字段追加在后面，三者都只在字段还没有出现时追加
_ORIGINAL, _DEFAULT, _MARKER, _ADAPTED = range(4)
_TRUE_VALUES = ("true", "on", "yes", "1")
_FALSE_VALUES = ("false", "off", "no", "0")


class InvalidPropertyError(RuntimeError):
    """查询对象的属性路径不合法：数组下标抛 NumberFormatException、InvalidPropertyException，标量字段的下标与嵌套路径
    抛 InvalidPropertyException、NullValueInNestedPathException（都不是绑定错误），由
    GlobalExceptionHandler#defaultExceptionHandler 按系统异常返回。"""


class _Mismatch(Exception):
    """一次赋值转换失败（内部控制流），携带对应的绑定错误。"""

    def __init__(self, error: ServiceException) -> None:
        super().__init__(error.msg)
        self.error = error


@dataclass(frozen=True, slots=True)
class _Source:
    group: int
    # 参数名（同组内按它排序）
    key: str
    # None 为 `_name` 标记：赋字段类型的空值
    values: list[str] | None


def _source_type(values: list[str]) -> str:
    """getParametersStartingWith：一个值为 String，多个值为 String[]。"""
    return "java.lang.String" if len(values) == 1 else "java.lang.String[]"


def _csv(values: list[str]) -> str:
    """转换服务失败后回退到默认的 PropertyEditor：多个值先用 `,` 连接（TypeConverterDelegate）。"""
    return values[0] if len(values) == 1 else ",".join(values)


class QueryBinder:
    """绑定 GET 查询对象，按 Spring 6.2.19 ServletRequestDataBinder 实跑（`tests/framework/fixtures/
    query_object_bind_probe.tsv`）：

    - 每个字段先取赋值来源（`_Source`）：原参数 `name`；没有时依次为 `!name` 默认值、`_name` 标记（Boolean 为
      false、数组为空、其余为 null）、`name[]` 空索引；
    - 标量字段：一个或多个值先按转换服务取第一个值转换；失败时整数、BigDecimal、Double、Boolean 回退到默认的
      PropertyEditor，多个值用 `,` 连接后转换（必然失败，按连接后的值报 String[]）；时间类型没有 PropertyEditor，
      按第一个值报错。`name[...]` 下标、字段为 null 时的 `name.xxx` 嵌套路径（autoGrowNestedPaths 无法新建
      Integer、LocalDateTime 等）按系统异常；String 为 null 时嵌套路径新建空串（`!name.xxx`、`_name[0]` 等在
      isWritableProperty 里同样新建）；
    - 转换错误先收集，同组按参数名取最前；全部转换成功后再按登记顺序执行校验，`check()` 抛出第一个错误。
    """

    def __init__(self, params: Params, zone: tzinfo) -> None:
        self.params = params
        self.zone = zone
        # 键为 (来源组, 参数名)
        self._errors: dict[tuple[int, str], ServiceException] = {}
        self._checks: list[Callable[[], None]] = []

    @classmethod
    async def of(cls, request: Request) -> QueryBinder:
        zone: tzinfo = request.app.state.time_zone
        return cls(await Params.of(request), zone)

    def _record(self, group: int, key: str, error: ServiceException) -> None:
        self._errors.setdefault((group, key), error)

    def _source(self, name: str) -> _Source | None:
        items = self.params.items()
        if name in items:
            return _Source(_ORIGINAL, name, items[name])
        for group, key in ((_DEFAULT, "!" + name), (_MARKER, "_" + name), (_ADAPTED, name + "[]")):
            if key in items:
                return _Source(group, key, None if group == _MARKER else items[key])
        return None

    def _paths(self, name: str, *, null: bool) -> None:
        """标量字段的属性路径：`name[...]`（不含 `name[]`）总是系统异常；`name.xxx` 在字段为 null 时系统异常，有值时
        找不到可写属性按 ignoreUnknownFields 忽略。null 指原参数赋值之后（嵌套路径排在 `name` 之后、追加项之前）。"""
        index, nested = name + "[", name + "."
        for key in self.params.items():
            if key.startswith(index) and key != name + "[]":
                raise InvalidPropertyError(f"Invalid property '{key}' of bean class: not an array, list or map")
            if null and key.startswith(nested):
                raise InvalidPropertyError(f"Could not instantiate property type for property path '{key}'")

    def _scalar(
        self, name: str, convert: Callable[[list[str]], Any], *, empty: Any = None, initial: Any = None
    ) -> tuple[bool, Any]:
        """非 String 标量字段：返回 (是否赋值, 值)。缺参或转换失败时字段保持初始值（PageParam 的 1、10，其余 null）。"""
        source = self._source(name)
        assigned, value = False, None
        if source is not None:
            if source.values is None:
                assigned, value = True, empty
            else:
                try:
                    assigned, value = True, convert(source.values)
                except _Mismatch as failure:
                    self._record(source.group, source.key, failure.error)
        original = value if assigned and source is not None and source.group == _ORIGINAL else initial
        self._paths(name, null=original is None)
        return assigned, value

    def string(self, name: str) -> str | None:
        """String 字段：多个值用 `,` 连接；空串原样保留（likeIfPresent、eqIfPresent 再判断）。"""
        self._paths(name, null=False)
        source = self._source(name)
        if source is not None:
            return None if source.values is None else ",".join(source.values)
        items = self.params.items()
        grown = (name + ".", "!" + name + ".", "_" + name + ".", "!" + name + "[", "_" + name + "[")
        return "" if any(key.startswith(grown) for key in items) else None

    def _number(
        self, name: str, bounds: tuple[int, int], java_type: str, initial: int | None = None
    ) -> tuple[bool, Any]:
        def convert(values: list[str]) -> int | None:
            # StringToNumberConverterFactory：空串为 null，其余去掉全部空白后 parseNumber
            if values[0] == "":
                return None
            value = parse_number(remove_whitespace(values[0]), *bounds)
            if value is not None:
                return value
            # CustomNumberEditor(allowEmpty)：没有文本为 null
            text = remove_whitespace(_csv(values))
            if not text:
                return None
            raise _Mismatch(property_mismatch(name, java_type, text, _source_type(values)))

        return self._scalar(name, convert, initial=initial)

    def int32(self, name: str) -> int | None:
        value: int | None = self._number(name, INT32_RANGE, "java.lang.Integer")[1]
        return value

    def int16(self, name: str) -> int | None:
        """Short 字段（生成代码，评审 R1-GLM-01）。"""
        return self._narrow(name, INT16_RANGE, "java.lang.Short")

    def int8(self, name: str) -> int | None:
        """Byte 字段（生成代码）：查询参数按 Byte.valueOf，只接受 -128～127（与请求体的 Jackson 不同）。"""
        return self._narrow(name, INT8_RANGE, "java.lang.Byte")

    def _narrow(self, name: str, bounds: tuple[int, int], java_type: str) -> int | None:
        def convert(values: list[str]) -> int | None:
            if values[0] == "":
                return None
            value, _ = parse_narrow(remove_whitespace(values[0]), *bounds)
            if value is not None:
                return value
            text = remove_whitespace(_csv(values))
            if not text:
                return None
            _, detail = parse_narrow(text, *bounds)
            raise _Mismatch(property_mismatch(name, java_type, text, _source_type(values), detail))

        result: int | None = self._scalar(name, convert)[1]
        return result

    def int64(self, name: str) -> int | None:
        value: int | None = self._number(name, INT64_RANGE, "java.lang.Long")[1]
        return value

    def boolean(self, name: str) -> bool | None:
        """Boolean 字段：StringToBooleanConverter 按 String#trim、小写后认 true/on/yes/1、false/off/no/0，空为 null；
        失败时 CustomBooleanEditor 的文案回显原值（多个值为连接后的值）。`_name` 标记为 false。"""

        def convert(values: list[str]) -> bool | None:
            text = trim_control(values[0]).lower()
            if text == "":
                return None
            if text in _TRUE_VALUES:
                return True
            if text in _FALSE_VALUES:
                return False
            raise _Mismatch(
                invalid_param(
                    f"Failed to convert property value of type '{_source_type(values)}' to required type "
                    f"'java.lang.Boolean' for property '{name}'; Invalid boolean value [{_csv(values)}]"
                )
            )

        value: bool | None = self._scalar(name, convert, empty=False)[1]
        return value

    def _temporal(self, name: str, java_type: str, parse: Callable[[str], Any], annotations: tuple[str, ...]) -> Any:
        """时间类型的单值字段（ArrayToObjectConverter 取第一个值，没有 PropertyEditor 回退）：没有文本
        （StringUtils#hasText）为 null；有文本时不去首尾空白解析，失败时按第一个值报错，目标类型带字段注解。"""

        def convert(values: list[str]) -> Any:
            text = values[0]
            if not has_text(text):
                return None
            parsed = parse(text)
            if parsed is None:
                raise _Mismatch(
                    invalid_param(
                        f"Failed to convert property value of type '{_source_type(values)}' to required type "
                        f"'{java_type}' for property '{name}'; Failed to convert from type [java.lang.String] to type "
                        f"[{' '.join((*annotations, java_type))}] for value [{text}]"
                    )
                )
            return parsed

        return self._scalar(name, convert)[1]

    def local_date(self, name: str, annotations: tuple[str, ...] = (SCHEMA,)) -> date | None:
        """`LocalDate` 字段：只认 ISO `yyyy-MM-dd`（Spring 的本地化短格式随服务端 Locale 变化，不支持）。"""
        result: date | None = self._temporal(name, "java.time.LocalDate", parse_iso_date, annotations)
        return result

    def local_time(self, name: str, annotations: tuple[str, ...] = (SCHEMA,)) -> time | None:
        """`LocalTime` 字段：只认 ISO `HH:mm[:ss[.fffffffff]]`。"""
        result: time | None = self._temporal(name, "java.time.LocalTime", parse_iso_time, annotations)
        return result

    def local_date_time(self, name: str, annotations: tuple[str, ...] = (SCHEMA,)) -> datetime | None:
        """没有 `@DateTimeFormat` 的 `LocalDateTime` 字段（生成代码的非区间条件）：只认 ISO `yyyy-MM-ddTHH:mm[:ss]`，
        `yyyy-MM-dd HH:mm:ss` 按转换失败（Spring 6.2.19 实测）。"""
        result: datetime | None = self._temporal(
            name, "java.time.LocalDateTime", lambda text: parse_iso_date_time(text, self.zone), annotations
        )
        return result

    def pattern_date_time(self, name: str, annotations: tuple[str, ...] = SCHEMA_FIRST) -> datetime | None:
        """单个 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime` 字段（JobLogPageReqVO 的 beginTime、
        endTime，注解顺序 FORMAT_FIRST）：按模式解析、失败回退 ISO（见 `parse_date_time`），没有文本按
        StringUtils#hasText（全角空格算空白，不间断空格、U+0085、U+FEFF 不算），其余见 `_temporal`。"""
        result: datetime | None = self._temporal(
            name, "java.time.LocalDateTime", lambda text: parse_date_time(text, self.zone), annotations
        )
        return result

    def decimal(self, name: str) -> Decimal | None:
        """`BigDecimal` 字段：去掉全部空白后按 `new BigDecimal` 的写法（只认 ASCII 数字），失败文案为
        NumberFormatException 的消息。"""

        def convert(values: list[str]) -> Decimal | None:
            if values[0] == "":
                return None
            trimmed = remove_whitespace(values[0])
            if big_decimal_error(trimmed) is None:
                return Decimal(trimmed)
            text = remove_whitespace(_csv(values))
            if not text:
                return None
            raise _Mismatch(
                invalid_param(
                    f"Failed to convert property value of type '{_source_type(values)}' to required type "
                    f"'java.math.BigDecimal' for property '{name}'; {big_decimal_error(text)}"
                )
            )

        value: Decimal | None = self._scalar(name, convert)[1]
        return value

    def double(self, name: str, java_type: str = "java.lang.Double") -> float | None:
        """`Double`、`Float` 字段（Spring NumberUtils#parseNumber：去掉全部空白后 `Double.valueOf`、`Float.valueOf`）：
        十进制与十六进制写法、`f`/`d` 后缀、`NaN`、`Infinity` 都能读，超出范围为 Infinity 或 0.0，Float 舍入到
        单精度（`app.framework.common.util.number`）；失败文案按 NumberFormatException。"""
        single = java_type == "java.lang.Float"

        def convert(values: list[str]) -> float | None:
            if values[0] == "":
                return None
            parsed = parse_float(remove_whitespace(values[0]), single)
            if parsed is not None:
                return parsed
            text = remove_whitespace(_csv(values))
            if not text:
                return None
            raise _Mismatch(property_mismatch(name, java_type, text, _source_type(values)))

        value: float | None = self._scalar(name, convert)[1]
        return value

    def _element(self, text: str, parse: Callable[[str], Any]) -> tuple[bool, Any]:
        """FormattingConversionService 的 ParserConverter：没有文本（StringUtils#hasText）为 null，否则按
        `@DateTimeFormat` 解析（不去首尾空白）。返回 (是否成功, 值)。"""
        if not has_text(text):
            return True, None
        parsed = parse(text)
        return parsed is not None, parsed

    def _array(self, name: str, source: _Source, parse: Callable[[str], Any], java_type: str) -> list[Any] | None:
        """整个数组赋值（`name`、`!name` 或 `name[]`）：单个值经 StringToArrayConverter 按 `,` 拆开、各段 String#trim；
        多个值经 ArrayToArrayConverter 逐个转换、不去空白。失败时记一条 TypeMismatch 并返回 None（字段不赋值）。文案按
        Spring 6.2.19 实测：单个值回显整个原值，多个值回显第一个值，目标元素类型不带注解。"""
        values = source.values
        if values is None:
            return []
        if len(values) == 1:
            raw = values[0]
            parts = [] if raw == "" else [trim_control(part) for part in raw.split(",")]
        else:
            parts = values
        result: list[Any] = []
        for part in parts:
            ok, value = self._element(part, parse)
            if not ok:
                self._record(
                    source.group,
                    source.key,
                    invalid_param(
                        f"Failed to convert property value of type '{_source_type(values)}' to required type "
                        f"'{java_type}[]' for property '{name}'; Failed to convert from type "
                        f"[java.lang.String] to type [{java_type}] for value [{values[0]}]"
                    ),
                )
                return None
            result.append(value)
        return result

    def time_range(self, name: str, annotations: tuple[str, ...] = SCHEMA_FIRST) -> TimeRange:
        """LocalDateTime 区间，见 `_range`。"""
        parse: Callable[[str], Any] = lambda text: parse_date_time(text, self.zone)  # noqa: E731
        start, end = self._range(name, parse, "java.time.LocalDateTime", annotations)
        return start, end

    def date_range(self, name: str, annotations: tuple[str, ...] = SCHEMA_FIRST) -> DateRange:
        """`LocalDate[]` 区间（同一个 `@DateTimeFormat` 模式，按模式取日期部分，失败时回退 ISO 日期），见 `_range`。"""
        start, end = self._range(name, parse_pattern_date, "java.time.LocalDate", annotations)
        return start, end

    def local_time_range(self, name: str, annotations: tuple[str, ...] = SCHEMA_FIRST) -> ClockRange:
        """`LocalTime[]` 区间（按模式取时间部分，失败时回退 ISO 时间），见 `_range`。"""
        start, end = self._range(name, parse_pattern_time, "java.time.LocalTime", annotations)
        return start, end

    def _range(
        self, name: str, parse: Callable[[str], Any], java_type: str, annotations: tuple[str, ...]
    ) -> tuple[Any, Any]:
        """时间数组字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`），按 Spring 6.2.19
        ServletRequestDataBinder 绑定全部元素（Mapper 的 betweenIfPresent 只用前两个）：

        - 原参数按名字排序依次赋值：先 `name` 整体赋值，再逐个 `name[下标]`（Vue3 qs 写法，按需加长数组，同一下标多个值
          取第一个、不去空白）；没有 `name` 时，`!name` 默认值、`_name` 标记（空数组）或 `name[]` 追加在最后，整体覆盖
          前面按下标赋的值；
        - 任一元素转换失败按「请求参数不正确」报错，下标形式的目标类型带字段注解（annotations，按源码顺序）；
        - 下标按 Integer#parseInt 解析，失败抛 NumberFormatException；下标为负时在转换值之前、不小于 256
          （autoGrowCollectionLimit）而数组不够长时在转换值之后抛 InvalidPropertyException：都不是绑定错误，按系统
          异常返回。
          `name.xxx` 嵌套路径只会新建空数组或找不到属性，不影响区间。
        """
        array: list[Any] | None = None
        source = self._source(name)
        if source is not None and source.group == _ORIGINAL:
            array = self._array(name, source, parse, java_type)
        prefix = name + "["
        indexed = sorted(
            (key, values)
            for key, values in self.params.items().items()
            if key.startswith(prefix) and key.endswith("]") and key != name + "[]"
        )
        target = " ".join((*annotations, java_type))
        for key, values in indexed:
            text = key[len(prefix) : -1]
            # PropertyTokenHolder 去掉成对的单引号或双引号
            if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
                text = text[1:-1]
            index = _parse_radix(text, 10, *INT32_RANGE)
            if index is None:
                raise InvalidPropertyError(f'For input string: "{text}"')
            if index < 0:
                # BeanPropertyBindingResult 开启 extractOldValueForEditor：转换前先 Array.get 取旧值，负下标即越界
                # （AbstractNestablePropertyAccessor#processKeyedProperty），值不合法也不会走到转换
                raise InvalidPropertyError(f"Invalid array index in property path '{key}'")
            ok, value = self._element(values[0], parse)
            if not ok:
                self._record(
                    _ORIGINAL,
                    key,
                    invalid_param(
                        f"Failed to convert property value of type '{_source_type(values)}' to required type "
                        f"'{java_type}' for property '{key}'; Failed to convert from type "
                        f"[java.lang.String] to type [{target}] for value [{values[0]}]"
                    ),
                )
                continue
            if array is None:
                array = []
            if len(array) <= index < _AUTO_GROW_COLLECTION_LIMIT:
                array.extend([None] * (index + 1 - len(array)))
            if not 0 <= index < len(array):
                raise InvalidPropertyError(f"Invalid array index in property path '{key}'")
            array[index] = value
        if source is not None and source.group != _ORIGINAL:
            converted = self._array(name, source, parse, java_type)
            if converted is not None:
                array = converted
        if not array:
            return (None, None)
        return (array[0], array[1] if len(array) > 1 else None)

    def page(self, *, validate: bool = True) -> PageParam:
        """继承的 PageParam：缺省 1/10；validate 为 True（接口参数带 @Valid）时登记校验：赋值为 null（空值、`_pageNo`
        标记等）触发 @NotNull，最小值 1，pageSize 最大 200。"""
        no_assigned, no = self._number("pageNo", INT32_RANGE, "java.lang.Integer", 1)
        size_assigned, size = self._number("pageSize", INT32_RANGE, "java.lang.Integer", 10)
        page = PageParam(
            page_no=1 if no is None else no,
            page_size=10 if size is None else size,
            no_null=no_assigned and no is None,
            size_null=size_assigned and size is None,
        )
        if validate:

            def check() -> None:
                if page.no_null:
                    raise invalid_param("页码不能为空")
                if page.page_no < 1:
                    raise invalid_param("页码最小值为 1")
                if page.size_null:
                    raise invalid_param("每页条数不能为空")
                if page.page_size < 1:
                    raise invalid_param("每页条数最小值为 1")
                if page.page_size > 200:
                    raise invalid_param("每页条数最大值为 200")

            self._checks.append(check)
        return page

    def validate(self, check: Callable[[], None]) -> None:
        """登记一条校验（抛出 ServiceException），在全部转换成功后按登记顺序执行。"""
        self._checks.append(check)

    def max_length(self, value: str | None, limit: int, message: str) -> None:
        """登记 @Size(max) 校验：null 合法，按 UTF-16 码元计数。"""

        def check() -> None:
            if value is not None and utf16_length(value) > limit:
                raise invalid_param(message)

        self._checks.append(check)

    def check(self) -> None:
        if self._errors:
            raise self._errors[min(self._errors)]
        for item in self._checks:
            item()
