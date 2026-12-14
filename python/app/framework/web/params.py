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
from datetime import UTC, date, datetime, time, tzinfo
from decimal import Decimal
from typing import Any

from starlette.requests import Request

from app.framework.exception import ServiceException, invalid_param, missing_param, type_mismatch
from app.framework.page import PageParam
from app.framework.text import has_text, remove_whitespace, trim_control, utf16_length
from app.framework.web.request import Params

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


def property_mismatch(name: str, java_type: str, value: str) -> ServiceException:
    """查询对象字段的 TypeMismatchException（BindException 的默认文案）。"""
    return invalid_param(
        f"Failed to convert property value of type 'java.lang.String' to required type '{java_type}' "
        f"for property '{name}'; For input string: \"{value}\""
    )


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
_ISO_DATE_TIME = re.compile(r"(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?", re.ASCII)


def parse_date_time(text: str, zone: tzinfo) -> datetime | None:
    """`yyyy-MM-dd HH:mm:ss`（严格），失败时回退 ISO `LocalDateTime.parse`（`yyyy-MM-ddTHH:mm[:ss[.fffffffff]]`，
    ISO_LOCAL_DATE_TIME 不区分大小写，`T` 可以写成 `t`；Spring 6.2.19 实跑见
    `tests/framework/test_pattern_date_time.py`）。
    年份只认 4 位：Java 还接受带 `+` 的 5 位以上年份，超出 datetime 的范围，按格式错误（第 13 节）。"""
    match = _DATE_TIME.fullmatch(text)
    fraction = "0"
    if match is None:
        match = _ISO_DATE_TIME.fullmatch(text)
        if match is None:
            return None
        fraction = match.group(7) or "0"
    year, month, day, hour, minute = (int(match.group(index)) for index in range(1, 6))
    second = int(match.group(6) or 0)
    try:
        return datetime(year, month, day, hour, minute, second, int(fraction.ljust(9, "0")[:6]), tzinfo=zone)
    except ValueError:
        return None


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
    """`LocalTime.parse`（ISO_LOCAL_TIME，`HH:mm[:ss[.fffffffff]]`，不去空白）；纳秒截到微秒。"""
    match = _ISO_TIME.fullmatch(text)
    if match is None:
        return None
    hour, minute, second = int(match[1]), int(match[2]), int(match[3] or 0)
    if hour > 23 or minute > 59 or second > 59:
        return None
    return time(hour, minute, second, int((match[4] or "").ljust(9, "0")[:6]))


def parse_iso_date_time(text: str, zone: tzinfo) -> datetime | None:
    """`LocalDateTime.parse`（ISO_LOCAL_DATE_TIME，`yyyy-MM-ddTHH:mm[:ss[.fffffffff]]`，`T` 不区分大小写），
    按服务时区。"""
    day, sep, clock = text.replace("t", "T", 1).partition("T")
    if not sep:
        return None
    parsed_day, parsed_clock = parse_iso_date(day), parse_iso_time(clock)
    if parsed_day is None or parsed_clock is None:
        return None
    return datetime.combine(parsed_day, parsed_clock, tzinfo=zone)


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
    """`new BigDecimal(text)` 的 NumberFormatException 文案（常见的几种）；能解析时为 None。"""
    if _BIG_DECIMAL.fullmatch(text):
        return None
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


class InvalidPropertyError(RuntimeError):
    """查询对象的数组下标不合法：Java 抛 NumberFormatException 或 InvalidPropertyException（不是绑定错误），由
    GlobalExceptionHandler#defaultExceptionHandler 按系统异常返回。"""


class QueryBinder:
    """绑定 GET 查询对象：先逐个字段做类型转换并收集错误，再按登记顺序执行校验；`check()` 抛出第一个错误。"""

    def __init__(self, params: Params, zone: tzinfo) -> None:
        self.params = params
        self.zone = zone
        # 键为 (是否排在最后, 参数名)：TreeMap 序之后再处理 adaptEmptyArrayIndices 追加的 `name[]`
        self._errors: dict[tuple[bool, str], ServiceException] = {}
        self._checks: list[Callable[[], None]] = []

    @classmethod
    async def of(cls, request: Request) -> QueryBinder:
        zone: tzinfo = request.app.state.time_zone
        return cls(await Params.of(request), zone)

    def _record(self, name: str, error: ServiceException, *, late: bool = False) -> None:
        self._errors.setdefault((late, name), error)

    def string(self, name: str) -> str | None:
        """String 字段：多个值用 `,` 连接；空串原样保留（likeIfPresent、eqIfPresent 再判断）。"""
        return self.params.string(name)

    def _number(self, name: str, bounds: tuple[int, int], java_type: str) -> int | None:
        values = self.params.all(name)
        if not values:
            return None
        trimmed = remove_whitespace(values[0])
        if not trimmed:
            return None
        value = parse_number(trimmed, *bounds)
        if value is None:
            self._record(name, property_mismatch(name, java_type, trimmed))
        return value

    def int32(self, name: str) -> int | None:
        return self._number(name, INT32_RANGE, "java.lang.Integer")

    def int64(self, name: str) -> int | None:
        return self._number(name, INT64_RANGE, "java.lang.Long")

    def boolean(self, name: str) -> bool | None:
        values = self.params.all(name)
        if not values:
            return None
        text = trim_control(values[0]).lower()
        if text == "":
            return None
        if text in ("true", "on", "yes", "1"):
            return True
        if text in ("false", "off", "no", "0"):
            return False
        self._record(name, property_mismatch(name, "java.lang.Boolean", trim_control(values[0])))
        return None

    def _single(self, name: str, java_type: str, parse: Callable[[str], Any]) -> Any:
        """没有 `@DateTimeFormat` 的单值字段（LocalDate、LocalTime、LocalDateTime 按 ISO，BigDecimal 按
        NumberUtils#parseNumber）：取第一个值，没有文本为 null；失败时按 Spring 6.2.19 DataBinder 实测的文案记一条
        TypeMismatch（`output/.../r12/java/bind-probe.tsv`）。"""
        values = self.params.all(name)
        if not values or not has_text(values[0]):
            return None
        text = values[0]
        value = parse(text)
        if value is None:
            detail = f"Failed to convert from type [java.lang.String] to type [{java_type}] for value [{text}]"
            if java_type == "java.math.BigDecimal":
                detail = big_decimal_error(remove_whitespace(text)) or detail
            self._record(
                name,
                invalid_param(
                    f"Failed to convert property value of type 'java.lang.String' to required type '{java_type}' "
                    f"for property '{name}'; {detail}"
                ),
            )
        return value

    def local_date(self, name: str) -> date | None:
        """`LocalDate` 字段：只认 ISO `yyyy-MM-dd`（Spring 的本地化短格式随服务端 Locale 变化，不支持）。"""
        result: date | None = self._single(name, "java.time.LocalDate", parse_iso_date)
        return result

    def local_time(self, name: str) -> time | None:
        """`LocalTime` 字段：只认 ISO `HH:mm[:ss[.fffffffff]]`。"""
        result: time | None = self._single(name, "java.time.LocalTime", parse_iso_time)
        return result

    def local_date_time(self, name: str) -> datetime | None:
        """没有 `@DateTimeFormat` 的 `LocalDateTime` 字段（生成代码的非区间条件）：只认 ISO `yyyy-MM-ddTHH:mm[:ss]`，
        `yyyy-MM-dd HH:mm:ss` 按转换失败（Spring 6.2.19 实测）。"""
        result: datetime | None = self._single(
            name, "java.time.LocalDateTime", lambda text: parse_iso_date_time(text, self.zone)
        )
        return result

    def pattern_date_time(self, name: str) -> datetime | None:
        """单个 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime` 字段（JobLogPageReqVO 的 beginTime、
        endTime）：多个值取第一个（ArrayToObjectConverter）；没有文本为 null（StringUtils#hasText，按
        Character#isWhitespace，全角空格算空白，不间断空格、U+0085、U+FEFF 不算）；有文本时不去首尾空白，按模式解析、
        失败回退 ISO（见 `parse_date_time`），仍失败时记一条类型错误，源类型单个值为 String、多个值为 String[]。
        对照 Spring 6.2.19 DataBinder 实跑（`tests/framework/fixtures/datetime_format_probe.tsv`）。"""
        values = self.params.all(name)
        if not values or not has_text(values[0]):
            return None
        text = values[0]
        parsed = parse_date_time(text, self.zone)
        if parsed is None:
            source = "java.lang.String" if len(values) == 1 else "java.lang.String[]"
            self._record(
                name,
                invalid_param(
                    f"Failed to convert property value of type '{source}' to required type "
                    f"'java.time.LocalDateTime' for property '{name}'; Failed to convert from type [java.lang.String] "
                    f"to type [@org.springframework.format.annotation.DateTimeFormat java.time.LocalDateTime] "
                    f"for value [{text}]"
                ),
            )
        return parsed

    def decimal(self, name: str) -> Decimal | None:
        """`BigDecimal` 字段：去掉全部空白后为空得到 null，否则按 `new BigDecimal` 的写法（只认 ASCII 数字）。"""

        def parse(text: str) -> Decimal | None:
            trimmed = remove_whitespace(text)
            return Decimal(trimmed) if _BIG_DECIMAL.fullmatch(trimmed) else None

        values = self.params.all(name)
        if not values or not remove_whitespace(values[0]):
            return None
        result: Decimal | None = self._single(name, "java.math.BigDecimal", parse)
        return result

    def double(self, name: str, java_type: str = "java.lang.Double") -> Decimal | None:
        """`Double`、`Float` 字段：去掉全部空白后为空得到 null，否则按十进制写法读成 Decimal 供比较；失败文案按
        `Double#valueOf` 的 NumberFormatException（未单独实跑；`1.5d`、`NaN`、十六进制等 Java 能读的写法这里按
        失败）。"""
        values = self.params.all(name)
        if not values or not remove_whitespace(values[0]):
            return None
        trimmed = remove_whitespace(values[0])
        if _BIG_DECIMAL.fullmatch(trimmed):
            return Decimal(trimmed)
        self._record(
            name,
            invalid_param(
                f"Failed to convert property value of type 'java.lang.String' to required type '{java_type}' "
                f"for property '{name}'; For input string: \"{trimmed}\""
            ),
        )
        return None

    def _temporal(self, text: str, parse: Callable[[str], Any]) -> tuple[bool, Any]:
        """FormattingConversionService 的 ParserConverter：没有文本（StringUtils#hasText）为 null，否则按
        `@DateTimeFormat` 解析（不去首尾空白）。返回 (是否成功, 值)。"""
        if not has_text(text):
            return True, None
        parsed = parse(text)
        return parsed is not None, parsed

    def _array(
        self, name: str, values: list[str], late: bool, parse: Callable[[str], Any], java_type: str
    ) -> list[Any] | None:
        """整个数组赋值（`name` 或 `name[]`）：单个值经 StringToArrayConverter 按 `,` 拆开、各段 String#trim；多个值
        经 ArrayToArrayConverter 逐个转换、不去空白。失败时记一条 TypeMismatch 并返回 None（字段不赋值）。文案按
        Spring 6.2.19 实测：单个值回显整个原值，多个值回显第一个值，目标元素类型不带注解。"""
        if len(values) == 1:
            raw = values[0]
            parts = [] if raw == "" else [trim_control(part) for part in raw.split(",")]
            source, shown = "java.lang.String", raw
        else:
            parts, source, shown = values, "java.lang.String[]", values[0]
        result: list[Any] = []
        for part in parts:
            ok, value = self._temporal(part, parse)
            if not ok:
                self._record(
                    name,
                    invalid_param(
                        f"Failed to convert property value of type '{source}' to required type "
                        f"'{java_type}[]' for property '{name}'; Failed to convert from type "
                        f"[java.lang.String] to type [{java_type}] for value [{shown}]"
                    ),
                    late=late,
                )
                return None
            result.append(value)
        return result

    def time_range(self, name: str) -> TimeRange:
        """LocalDateTime 区间，见 `_range`。"""
        start, end = self._range(name, lambda text: parse_date_time(text, self.zone), "java.time.LocalDateTime")
        return start, end

    def date_range(self, name: str) -> DateRange:
        """`LocalDate[]` 区间（同一个 `@DateTimeFormat` 模式，按模式取日期部分，失败时回退 ISO 日期），见 `_range`。"""
        start, end = self._range(name, parse_pattern_date, "java.time.LocalDate")
        return start, end

    def local_time_range(self, name: str) -> ClockRange:
        """`LocalTime[]` 区间（按模式取时间部分，失败时回退 ISO 时间），见 `_range`。"""
        start, end = self._range(name, parse_pattern_time, "java.time.LocalTime")
        return start, end

    def _range(self, name: str, parse: Callable[[str], Any], java_type: str) -> tuple[Any, Any]:
        """时间数组字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`），按 Spring 6.2.19
        ServletRequestDataBinder 绑定全部元素（Mapper 的 betweenIfPresent 只用前两个）：

        - 参数按名字排序依次赋值：先 `name` 整体赋值，再逐个 `name[下标]`（Vue3 qs 写法，按需加长数组，同一下标多个值
          取第一个、不去空白）；`name[]` 只在没有 `name` 时生效，由 WebDataBinder#adaptEmptyArrayIndices 移到最后；
        - 任一元素转换失败按「请求参数不正确」报错（同一字段只记第一条，多个字段取参数名最小的）；
        - 下标按 Integer#parseInt 解析，失败抛 NumberFormatException；转换后的下标为负或不小于 256
          （autoGrowCollectionLimit）而数组不够长时抛 InvalidPropertyException：两者都不是绑定错误，按系统异常返回。
        """
        array: list[Any] | None = None
        plain = self.params.all_exact(name)
        if plain:
            array = self._array(name, plain, False, parse, java_type)
        prefix = name + "["
        indexed = sorted(
            (key, values)
            for key, values in self.params.items().items()
            if key.startswith(prefix) and key.endswith("]") and key != name + "[]"
        )
        for key, values in indexed:
            text = key[len(prefix) : -1]
            # PropertyTokenHolder 去掉成对的单引号或双引号
            if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
                text = text[1:-1]
            index = _parse_radix(text, 10, *INT32_RANGE)
            if index is None:
                raise InvalidPropertyError(f'For input string: "{text}"')
            ok, value = self._temporal(values[0], parse)
            if not ok:
                source = "java.lang.String" if len(values) == 1 else "java.lang.String[]"
                self._record(
                    key,
                    invalid_param(
                        f"Failed to convert property value of type '{source}' to required type "
                        f"'{java_type}' for property '{key}'; Failed to convert from type "
                        f"[java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat "
                        f"{java_type}] for value [{values[0]}]"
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
        if not plain:
            adapted = self.params.all_exact(name + "[]")
            if adapted:
                converted = self._array(name, adapted, True, parse, java_type)
                if converted is not None:
                    array = converted
        if not array:
            return (None, None)
        return (array[0], array[1] if len(array) > 1 else None)

    def page(self, *, validate: bool = True) -> PageParam:
        """继承的 PageParam：缺省 1/10；validate 为 True（接口参数带 @Valid）时登记校验：传了空值按 null 触发
        @NotNull，最小值 1，pageSize 最大 200。"""
        no_present = bool(self.params.all("pageNo"))
        size_present = bool(self.params.all("pageSize"))
        errors_before = set(self._errors)
        no = self.int32("pageNo")
        size = self.int32("pageSize")
        no_failed = (False, "pageNo") in self._errors and (False, "pageNo") not in errors_before
        size_failed = (False, "pageSize") in self._errors and (False, "pageSize") not in errors_before
        page = PageParam(
            page_no=1 if no is None else no,
            page_size=10 if size is None else size,
            no_null=no_present and no is None and not no_failed,
            size_null=size_present and size is None and not size_failed,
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
