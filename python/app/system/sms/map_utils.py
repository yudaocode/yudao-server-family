"""渠道客户端用到的 Java / Hutool 语义（同 Go 参照 `system/sms/map_utils.go`）：HashMap 遍历顺序、LinkedHashMap 去重、
Hutool JSON 的读取与写出、JSONObject 的取值转换（getStr、getBool、getInt、getLong、getLocalDateTime）、
HttpUtil.decodeParamMap 以及若干 JDK 字符串与时间解析。期望值来自 Java 探针的实测输出（Hutool 5.8.48、JDK 17）。

Java LocalDateTime 的年份范围远大于 Python datetime（1–9999），这里的墙上时间用 `WallClock` 表示，交给调用方时再换成
datetime；超出 datetime 范围的处理见 `WallClock.to_datetime` 与各调用点。
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from enum import IntEnum
from typing import Any

from app.framework.apilog.json_sanitize import double_text
from app.framework.common.util.json import JsonValue, NumberText
from app.system.sms.types import JavaError, KeyValue

# ========== java.util.HashMap 的遍历顺序 ==========


def java_string_hash(text: str) -> int:
    """String#hashCode：按 UTF-16 码元计算，结果是 32 位无符号值。"""
    data = text.encode("utf-16-be", "surrogatepass")
    value = 0
    for index in range(0, len(data), 2):
        value = (31 * value + (data[index] << 8 | data[index + 1])) & 0xFFFFFFFF
    return value


@dataclass(slots=True)
class _HashEntry[V]:
    key: str
    hash: int
    value: V


class JavaHashMap[V]:
    """java.util.HashMap<String, V> 的桶结构：初始容量 16、负载因子 0.75，put 在桶尾追加，键已存在时原地替换值，
    扩容时每个桶按原顺序拆成低位、高位两个桶。不实现红黑树化（桶内达到 8 个且容量不小于 64 才会发生，模板参数
    不会碰到）。"""

    def __init__(self) -> None:
        self._table: list[list[_HashEntry[V]]] = []
        self._threshold = 0
        self.size = 0

    def _resize(self) -> None:
        if not self._table:
            self._table = [[] for _ in range(16)]
            self._threshold = 12
            return
        capacity = len(self._table) * 2
        table: list[list[_HashEntry[V]]] = [[] for _ in range(capacity)]
        for bucket in self._table:
            for entry in bucket:
                table[entry.hash & (capacity - 1)].append(entry)
        self._table = table
        self._threshold *= 2

    def put(self, key: str, value: V) -> None:
        hashed = java_string_hash(key)
        hashed ^= hashed >> 16
        if not self._table:
            self._resize()
        bucket = self._table[hashed & (len(self._table) - 1)]
        for entry in bucket:
            if entry.key == key:
                entry.value = value
                return
        bucket.append(_HashEntry(key, hashed, value))
        self.size += 1
        if self.size > self._threshold:
            self._resize()

    def items(self) -> Iterator[tuple[str, V]]:
        """按 HashMap 的遍历顺序（桶序，桶内按插入序）。"""
        for bucket in self._table:
            for entry in bucket:
                yield entry.key, entry.value


def hash_map_entries(params: list[KeyValue]) -> list[KeyValue]:
    """Hutool CollStreamUtil.toMap(list, KeyValue::getKey, KeyValue::getValue) 得到的 HashMap 的遍历顺序：重复的键在
    原位置换成后面的值。"""
    table: JavaHashMap[JsonValue] = JavaHashMap()
    for param in params:
        table.put(param.key, param.value)
    return [KeyValue(key, value) for key, value in table.items()]


def linked_map_entries(params: list[KeyValue]) -> list[KeyValue]:
    """yudao MapUtils.convertMap 得到的 LinkedHashMap 的遍历顺序：重复的键保留第一次出现的位置、取最后的值。"""
    values: dict[str, JsonValue] = {}
    for param in params:
        values[param.key] = param.value
    return [KeyValue(key, value) for key, value in values.items()]


# ========== JDK 字符串与数字 ==========

_JAVA_TRIM_CHARS = "".join(chr(code) for code in range(0x21))


def java_trim(text: str) -> str:
    """String#trim：去掉首尾不大于 U+0020 的字符。"""
    return text.strip(_JAVA_TRIM_CHARS)


def java_split_space_len(text: str) -> int:
    """text.split(" ").length：没有空格时为 1（含空串），否则去掉末尾的空串。"""
    parts = text.split(" ")
    if len(parts) == 1:
        return 1
    while parts and parts[-1] == "":
        parts.pop()
    return len(parts)


def sub_before_last_space(text: str) -> str:
    """Hutool StrUtil.subBefore(text, " ", true)。"""
    if text == "":
        return text
    position = text.rfind(" ")
    if position == -1:
        return text
    return text[:position]


def sub_after_last_space(text: str) -> str:
    """Hutool StrUtil.subAfter(text, " ", true)：没有空格或空格在末尾时为空串。"""
    if text == "":
        return ""
    position = text.rfind(" ")
    if position in (-1, len(text) - 1):
        return ""
    return text[position + 1 :]


_URL_SAFE = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-*_")


def java_url_encode(text: str) -> str:
    """URLEncoder.encode(text, UTF_8)：字母数字与 `.-*_` 原样，空格为 `+`，其余按 UTF-8 字节 %XX（大写）；落单的代理项
    按 Java 的 getBytes 写成 `?`。"""
    parts: list[str] = []
    for byte in text.encode("utf-8", "replace"):
        if byte in _URL_SAFE:
            parts.append(chr(byte))
        elif byte == 0x20:
            parts.append("+")
        else:
            parts.append(f"%{byte:02X}")
    return "".join(parts)


def percent_code(text: str) -> str:
    """阿里云签名用的编码：表单编码后 `+`→`%20`、`*`→`%2A`、`%7E`→`~`。"""
    return java_url_encode(text).replace("+", "%20").replace("*", "%2A").replace("%7E", "~")


def java_digit(ch: str) -> int:
    """Character.digit(char, 10)：Unicode 十进制数字（Nd）的值，不是数字为 -1。Java 按 UTF-16 码元逐个判断，增补平面的
    数字是两个代理项，都不是数字。"""
    code = ord(ch)
    if 0x30 <= code <= 0x39:
        return code - 0x30
    if code < 0x80 or code > 0xFFFF:
        return -1
    return unicodedata.decimal(ch, -1)


def number_format_exception(message: str) -> JavaError:
    return JavaError("NumberFormatException", message)


def java_parse_integer(text: str | None, bits: int) -> int:
    """Long.valueOf / Integer.valueOf(String) 的解析与异常文案：text 为 None 对应 Java null。"""
    if text is None:
        raise number_format_exception("Cannot parse null string")
    failure = number_format_exception(f'For input string: "{text}"')
    if text == "":
        raise failure
    negative = False
    start = 0
    if text[0] in "+-":
        negative = text[0] == "-"
        start = 1
        if len(text) == 1:
            raise failure
    limit = (1 << (bits - 1)) - (0 if negative else 1)
    value = 0
    for ch in text[start:]:
        digit = java_digit(ch)
        if digit < 0:
            raise failure
        value = value * 10 + digit
        if value > limit:
            raise failure
    return -value if negative else value


# ========== 墙上时间（Java LocalDateTime） ==========


def _days_from_civil(year: int, month: int, day: int) -> int:
    """前推格里历日期距 1970-01-01 的天数（任意年份）。"""
    year -= 1 if month <= 2 else 0
    era = year // 400
    year_of_era = year - era * 400
    day_of_year = (153 * (month + (-3 if month > 2 else 9)) + 2) // 5 + day - 1
    day_of_era = year_of_era * 365 + year_of_era // 4 - year_of_era // 100 + day_of_year
    return era * 146097 + day_of_era - 719468


def _civil_from_days(days: int) -> tuple[int, int, int]:
    days += 719468
    era = days // 146097
    day_of_era = days - era * 146097
    year_of_era = (day_of_era - day_of_era // 1460 + day_of_era // 36524 - day_of_era // 146096) // 365
    day_of_year = day_of_era - (365 * year_of_era + year_of_era // 4 - year_of_era // 100)
    shifted = (5 * day_of_year + 2) // 153
    day = day_of_year - (153 * shifted + 2) // 5 + 1
    month = shifted + (3 if shifted < 10 else -9)
    return year_of_era + era * 400 + (1 if month <= 2 else 0), month, day


def _is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _days_in_month(year: int, month: int) -> int:
    if month == 2:
        return 29 if _is_leap(year) else 28
    return 30 if month in (4, 6, 9, 11) else 31


@dataclass(frozen=True, slots=True)
class WallClock:
    """Java LocalDateTime：前推格里历的墙上时间，年份不限于 1–9999，精度到纳秒。"""

    year: int
    month: int
    day: int
    hour: int = 0
    minute: int = 0
    second: int = 0
    nano: int = 0

    @classmethod
    def from_epoch(cls, seconds: int, nano: int = 0) -> WallClock:
        """距 1970-01-01T00:00 的秒数与纳秒（不按时区换算）。"""
        days, second_of_day = divmod(seconds, 86400)
        year, month, day = _civil_from_days(days)
        hour, rest = divmod(second_of_day, 3600)
        minute, second = divmod(rest, 60)
        return cls(year, month, day, hour, minute, second, nano)

    @classmethod
    def normalized(cls, year: int, month: int, day: int, hour: int, minute: int, second: int, nano: int) -> WallClock:
        """各字段越界时向后进位（同 Go time.Date 与 Java 宽松历法）。"""
        year += (month - 1) // 12
        month = (month - 1) % 12 + 1
        days = _days_from_civil(year, month, 1) + day - 1
        seconds, nano = divmod(
            (days * 86400 + hour * 3600 + minute * 60 + second) * 1_000_000_000 + nano, 1_000_000_000
        )
        return cls.from_epoch(seconds, nano)

    @classmethod
    def from_datetime(cls, value: datetime) -> WallClock:
        return cls(value.year, value.month, value.day, value.hour, value.minute, value.second, value.microsecond * 1000)

    def epoch_seconds(self) -> int:
        return (
            _days_from_civil(self.year, self.month, self.day) * 86400
            + self.hour * 3600
            + self.minute * 60
            + self.second
        )

    def to_datetime(self) -> datetime | None:
        """不带时区的 datetime（纳秒截到微秒）；年份超出 1–9999 时为 None。"""
        if not 1 <= self.year <= 9999:
            return None
        return datetime(self.year, self.month, self.day, self.hour, self.minute, self.second, self.nano // 1000)

    def __str__(self) -> str:
        """LocalDateTime#toString。"""
        if self.year < 0:
            year = f"-{-self.year:04d}"
        elif self.year > 9999:
            year = f"+{self.year}"
        else:
            year = f"{self.year:04d}"
        text = f"{year}-{self.month:02d}-{self.day:02d}T{self.hour:02d}:{self.minute:02d}"
        if self.second > 0 or self.nano > 0:
            text += f":{self.second:02d}"
            if self.nano == 0:
                pass
            elif self.nano % 1_000_000 == 0:
                text += f".{self.nano // 1_000_000:03d}"
            elif self.nano % 1000 == 0:
                text += f".{self.nano // 1000:06d}"
            else:
                text += f".{self.nano:09d}"
        return text


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def wall_clock_at(seconds: int, nano: int, zone: tzinfo) -> WallClock | None:
    """时刻（距纪元的秒与纳秒）在时区里的墙上时间；超出 Python datetime 的范围时为 None。"""
    try:
        local = (_EPOCH + timedelta(seconds=seconds)).astimezone(zone)
    except (OverflowError, ValueError):
        return None
    return WallClock(local.year, local.month, local.day, local.hour, local.minute, local.second, nano)


def _in_zone(wall: WallClock, zone: tzinfo) -> WallClock:
    """time.Date(.., loc) 对夏令时缺口里的墙上时间向后调整（Asia/Shanghai 等没有夏令时的时区原样）。"""
    local = wall.to_datetime()
    if local is None:
        return wall
    try:
        aware = local.replace(tzinfo=zone)
        adjusted = aware.astimezone(UTC).astimezone(zone)
    except (OverflowError, ValueError):
        return wall
    if adjusted.replace(tzinfo=None) == local:
        return wall
    return WallClock(
        adjusted.year, adjusted.month, adjusted.day, adjusted.hour, adjusted.minute, adjusted.second, wall.nano
    )


# ========== java.time.Instant#parse ==========

_INSTANT = re.compile(
    r"([+-][0-9]{5,10}|[+-]?[0-9]{4})-([0-9]{2})-([0-9]{2})[Tt]([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.([0-9]{0,9}))?([Zz]|[+-][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)"
)


def java_parse_instant_utc(text: str | None) -> WallClock:
    """Instant.parse(text) 之后取 UTC 的墙上时间（LocalDateTime.ofInstant(.., UTC)）。text 为 None 对应 Java null
    （NullPointerException）。解析失败的异常消息里的下标只给出 0，Java 会给出实际出错的位置。"""
    if text is None:
        raise JavaError("NullPointerException", "text")
    failure = JavaError("DateTimeParseException", f"Text '{text}' could not be parsed at index 0")
    match = _INSTANT.fullmatch(text)
    if match is None:
        raise failure
    year = int(match[1])
    if not -1_000_000_000 <= year <= 1_000_000_000:
        raise failure
    month, day, hour, minute, second = (int(match[index]) for index in range(2, 7))
    fraction = match[7] or ""
    nano = int(fraction.ljust(9, "0")) if fraction else 0
    if month < 1 or month > 12 or day < 1 or minute > 59 or second > 60:
        raise failure
    # 闰秒 60 按 59 秒处理；24:00:00 是次日零点
    if second == 60:
        second = 59
    extra_day = False
    if hour == 24:
        if minute != 0 or second != 0 or nano != 0:
            raise failure
        hour, extra_day = 0, True
    elif hour > 23:
        raise failure
    if day > _days_in_month(year, month):
        raise failure
    offset = 0
    zone = match[8]
    if zone not in ("Z", "z"):
        sign = -1 if zone[0] == "-" else 1
        offset_hour = int(zone[1:3])
        offset_minute = int(zone[4:6])
        offset_second = int(zone[7:9]) if len(zone) == 9 else 0
        if (
            offset_hour > 18
            or offset_minute > 59
            or offset_second > 59
            or (offset_hour == 18 and (offset_minute > 0 or offset_second > 0))
        ):
            raise failure
        offset = sign * (offset_hour * 3600 + offset_minute * 60 + offset_second)
    seconds = WallClock(year, month, day, hour, minute, second).epoch_seconds()
    if extra_day:
        seconds += 86400
    return WallClock.from_epoch(seconds - offset, nano)


# ========== Hutool JSON ==========


class Kind(IntEnum):
    NULL = 0
    BOOL = 1  # Boolean
    STRING = 2  # String
    INT = 3  # Integer 或 Long：text 是十进制文本
    DECIMAL = 4  # BigDecimal：text 是 JSON 里的数字文本
    RAW = 5  # 已按 Hutool 写出规则渲染的数字文本（来自 Java Double），只用于写出
    OBJECT = 6  # JSONObject（有序）
    ARRAY = 7  # JSONArray


def json_exception(message: str) -> JavaError:
    return JavaError("JSONException", message)


def class_cast_exception(source: str) -> JavaError:
    return JavaError("ClassCastException", f"class {source} cannot be cast to class cn.hutool.json.JSONObject")


def null_pointer(message: str) -> JavaError:
    """Java 空指针时 JDK 17 的详细消息，只给出能确定的调用点。"""
    return JavaError("NullPointerException", message)


MAX_JSON_DEPTH = 1000
# 数字文本的长度上限，更长的不按 BigDecimal 处理（回调接口不需要登录，避免超长数字拖慢解析）
MAX_NUMBER_TEXT = 4096
# 写成不带指数的文本时允许的小数位数 / 补零个数，超出时退回 BigDecimal#toString（Java 会写出巨大的文本）
MAX_PLAIN_SCALE = 100_000

# CharUtil.isBlankChar：Go unicode.IsSpace 的字符、Zs 类，以及 Hutool 额外列出的几个
_HUTOOL_BLANKS = frozenset(
    "\t\n\x0b\x0c\r \x85\xa0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff\u202a\x00\u3164\u2800"
    + "".join(chr(code) for code in range(0x2000, 0x200B))
)


def hutool_blank(ch: str) -> bool:
    """CharUtil.isBlankChar：Hutool trim、isBlank 认作空白的字符。"""
    return ch in _HUTOOL_BLANKS or unicodedata.category(ch) == "Zs"


def hutool_trim(text: str) -> str:
    start = 0
    end = len(text)
    while start < end and hutool_blank(text[start]):
        start += 1
    while end > start and hutool_blank(text[end - 1]):
        end -= 1
    return text[start:end]


@dataclass(slots=True)
class HutoolValue:
    """Hutool 读到的 JSON 值。对象保持键的出现顺序，重复的键保留第一次的位置、取最后的值。"""

    kind: Kind
    flag: bool = False
    text: str = ""
    keys: list[str] = field(default_factory=list)
    items: list[HutoolValue] = field(default_factory=list)

    # ---------- 读取 ----------

    def get(self, key: str) -> HutoolValue | None:
        """JSONObject#get(key)：不是对象或没有该键时为 None（Java null）；值为 JSON null 时是 Kind.NULL。"""
        if self.kind != Kind.OBJECT:
            return None
        for index, name in enumerate(self.keys):
            if name == key:
                return self.items[index]
        return None

    def contains_key(self, key: str) -> bool:
        return self.get(key) is not None

    # ---------- 写出 ----------

    def write_hutool(self, ignore_null: bool) -> str:
        """JSONObject / JSONArray#toString。ignore_null 为真时跳过 null 成员与 null 元素（toJsonStr 的默认配置），
        为假时写出 null（从文本解析出来的对象）。"""
        parts: list[str] = []
        self._write(parts, ignore_null)
        return "".join(parts)

    def _write(self, parts: list[str], ignore_null: bool) -> None:
        kind = self.kind
        if kind == Kind.NULL:
            parts.append("null")
        elif kind == Kind.BOOL:
            parts.append("true" if self.flag else "false")
        elif kind == Kind.STRING:
            parts.append(hutool_quote(self.text))
        elif kind in (Kind.INT, Kind.RAW):
            parts.append(self.text)
        elif kind == Kind.DECIMAL:
            decimal = parse_big_dec(self.text)
            parts.append(self.text if decimal is None else decimal.stripped_plain())
        elif kind == Kind.OBJECT:
            parts.append("{")
            first = True
            for key, item in zip(self.keys, self.items, strict=True):
                if ignore_null and item.kind == Kind.NULL:
                    continue
                if not first:
                    parts.append(",")
                first = False
                parts.append(hutool_quote(key))
                parts.append(":")
                item._write(parts, ignore_null)
            parts.append("}")
        else:
            parts.append("[")
            first = True
            for item in self.items:
                if ignore_null and item.kind == Kind.NULL:
                    continue
                if not first:
                    parts.append(",")
                first = False
                item._write(parts, ignore_null)
            parts.append("]")

    # ---------- 取值转换 ----------

    def to_str(self) -> str | None:
        """JSONObject#getStr / Convert.toStr：null 为 None，对象与数组是 Hutool 的 JSON 文本（保留 null 成员）。"""
        kind = self.kind
        if kind == Kind.NULL:
            return None
        if kind == Kind.BOOL:
            return "true" if self.flag else "false"
        if kind in (Kind.STRING, Kind.INT, Kind.RAW):
            return self.text
        if kind == Kind.DECIMAL:
            decimal = parse_big_dec(self.text)
            return self.text if decimal is None else decimal.java_string()
        return self.write_hutool(False)

    def str_of(self, key: str) -> str | None:
        """对象里某个键的 getStr，缺少键为 None。"""
        item = self.get(key)
        return None if item is None else item.to_str()

    def boolean(self) -> bool | None:
        """Convert.toBool(value, null)：null 为 None；数字不为 0 即真；其余按文本（去空白、转小写）是否在 TRUE_SET 内，
        不在时为假（不是 None）。"""
        kind = self.kind
        if kind == Kind.NULL:
            return None
        if kind == Kind.BOOL:
            return self.flag
        if kind == Kind.INT:
            return self.text != "0"
        if kind == Kind.DECIMAL:
            return float(self.text) != 0
        text = self.to_str()
        assert text is not None
        return hutool_trim(text).lower() in HUTOOL_TRUE_SET

    def long(self) -> int | None:
        """JSONObject#getLong：无法转换为 None；数字取 longValue，布尔为 1 或 0，文本见 string_to_integer。"""
        kind = self.kind
        value: int | None
        if kind == Kind.BOOL:
            value = 1 if self.flag else 0
        elif kind == Kind.INT:
            value = int(self.text)
        elif kind == Kind.DECIMAL:
            decimal = parse_big_dec(self.text)
            value = None if decimal is None else decimal.truncated()
        elif kind == Kind.STRING:
            value = string_to_integer(self.text)
        else:
            value = None
        return None if value is None else wrap_int64(value)

    def integer(self) -> int | None:
        """JSONObject#getInt：同 long，再取低 32 位。"""
        value = self.long()
        if value is None:
            return None
        value &= 0xFFFFFFFF
        return value - (1 << 32) if value >= 1 << 31 else value

    def local_date_time(self, zone: tzinfo, now: datetime) -> WallClock | None:
        """JSONObject#getLocalDateTime(key, null)：数字按毫秒时间戳（落在 zone 里），文本按 hutool_parse_date；
        无法转换为 None。时间戳超出 Python datetime 的范围时也为 None（Java 能表示）。"""
        if self.kind in (Kind.INT, Kind.DECIMAL):
            millis = self.long()
            if millis is None:
                return None
            seconds, rest = divmod(millis, 1000)
            return wall_clock_at(seconds, rest * 1_000_000, zone)
        if self.kind in (Kind.STRING, Kind.BOOL):
            text = self.to_str()
            assert text is not None
            return hutool_parse_date(text, zone, now)
        return None

    # ---------- JSONGetter#getJSONObject / getJSONArray ----------

    def as_object(self) -> HutoolValue | None:
        """JSONObject#getJSONObject(key) 与 JSONArray#getJSONObject(i) 对值的转换：null 为 None，对象原样，文本按
        JSON 对象解析，数字与布尔是空对象，数组抛 ClassCastException。"""
        kind = self.kind
        if kind == Kind.NULL:
            return None
        if kind == Kind.OBJECT:
            return self
        if kind == Kind.STRING:
            return hutool_parse_json(self.text, False)
        if kind == Kind.ARRAY:
            raise class_cast_exception("cn.hutool.json.JSONArray")
        return HutoolValue(Kind.OBJECT)

    def as_array(self) -> HutoolValue | None:
        """JSONObject#getJSONArray(key) 对值的转换：null 为 None，数组原样，文本按 JSON 数组解析，对象抛
        ClassCastException，数字与布尔抛 JSONException。"""
        kind = self.kind
        if kind == Kind.NULL:
            return None
        if kind == Kind.ARRAY:
            return self
        if kind == Kind.STRING:
            return hutool_parse_json(self.text, True)
        if kind == Kind.OBJECT:
            raise JavaError(
                "ClassCastException",
                "class cn.hutool.json.JSONObject cannot be cast to class cn.hutool.json.JSONArray",
            )
        raise json_exception("JSONArray initial value should be a string or collection or array.")

    def object_at(self, index: int) -> HutoolValue | None:
        """JSONArray#getJSONObject(i)：越界与 null 元素都是 None。"""
        if self.kind != Kind.ARRAY or index < 0 or index >= len(self.items):
            return None
        return self.items[index].as_object()

    def object_of(self, key: str) -> HutoolValue | None:
        """JSONObject#getJSONObject(key)：缺少键与 null 为 None。"""
        item = self.get(key)
        return None if item is None else item.as_object()

    def array_of(self, key: str) -> HutoolValue | None:
        """JSONObject#getJSONArray(key)：缺少键与 null 为 None。"""
        item = self.get(key)
        return None if item is None else item.as_array()


class _Pairs(list[tuple[str, Any]]):
    """json 解析出的对象成员（保留重复的键，交给 _convert 去重）。"""


class _JsonSyntaxError(Exception):
    pass


def _reject_constant(name: str) -> Any:
    raise _JsonSyntaxError(name)


_DECODER = json.JSONDecoder(
    object_pairs_hook=_Pairs, parse_int=NumberText, parse_float=NumberText, parse_constant=_reject_constant
)
_SURROGATE = re.compile("[\ud800-\udfff]")
_INT64_MIN = -(1 << 63)
_INT64_MAX = (1 << 63) - 1


def _clean(text: str) -> str:
    """落单的代理项换成 U+FFFD（同 Go encoding/json）。"""
    return _SURROGATE.sub("\ufffd", text) if _SURROGATE.search(text) else text


def classify_number(text: str) -> HutoolValue:
    """Hutool JSONTokener 对数字的归类：没有小数点与指数的按 Integer、Long；超出 Long 与 `-0` 是字符串；其余是
    BigDecimal。"""
    if not any(ch in text for ch in ".eE"):
        if text == "-0" or len(text) > 20:
            return HutoolValue(Kind.STRING, text=text)
        number = int(text)
        if _INT64_MIN <= number <= _INT64_MAX:
            return HutoolValue(Kind.INT, text=str(number))
        return HutoolValue(Kind.STRING, text=text)
    return HutoolValue(Kind.DECIMAL, text=text)


def _convert(raw: Any, depth: int, drop_null: bool) -> HutoolValue:
    if raw is None:
        return HutoolValue(Kind.NULL)
    if isinstance(raw, bool):
        return HutoolValue(Kind.BOOL, flag=raw)
    if isinstance(raw, NumberText):
        return classify_number(str(raw))
    if isinstance(raw, str):
        return HutoolValue(Kind.STRING, text=_clean(raw))
    if depth + 1 > MAX_JSON_DEPTH:
        raise _JsonSyntaxError("depth")
    if isinstance(raw, _Pairs):
        result = HutoolValue(Kind.OBJECT)
        index: dict[str, int] = {}
        for raw_key, raw_item in raw:
            key = _clean(raw_key)
            item = _convert(raw_item, depth + 1, drop_null)
            if key in index:
                result.items[index[key]] = item
                continue
            index[key] = len(result.keys)
            result.keys.append(key)
            result.items.append(item)
        if drop_null:
            kept = [(key, item) for key, item in zip(result.keys, result.items, strict=True) if item.kind != Kind.NULL]
            result.keys = [key for key, _ in kept]
            result.items = [item for _, item in kept]
        return result
    assert isinstance(raw, list)
    array = HutoolValue(Kind.ARRAY)
    for raw_item in raw:
        item = _convert(raw_item, depth + 1, drop_null)
        if drop_null and item.kind == Kind.NULL:
            continue
        array.items.append(item)
    return array


def hutool_parse_json(text: str, as_array: bool) -> HutoolValue:
    """JSONUtil.parseObj(text)（as_array 为假）或 JSONUtil.parseArray(text)。解析对象时保留 null 成员；解析数组时
    丢弃 null 成员与 null 元素（Hutool 此时按忽略 null 创建）。只接受标准 JSON：Hutool 另外容忍单引号、无引号的键、
    尾逗号、XML 等，这里一律按解析失败处理。文本后面多余的内容与 Hutool 一样被忽略。"""
    text = hutool_trim(text)
    want = "[" if as_array else "{"
    if text == "" or text[0] != want:
        if as_array:
            raise json_exception("A JSONArray text must start with '['")
        raise json_exception("A JSONObject text must begin with '{'")
    try:
        raw, _ = _DECODER.raw_decode(text)
        return _convert(raw, 0, as_array)
    except (ValueError, RecursionError, _JsonSyntaxError):
        raise json_exception("JSON 格式不正确") from None


# ---------- java.math.BigDecimal ----------

_DECIMAL = re.compile(r"(-?)([0-9]+)(?:\.([0-9]+))?(?:[eE]([+-]?[0-9]+))?")
_MAX_INT32 = (1 << 31) - 1


@dataclass(frozen=True, slots=True)
class BigDec:
    """java.math.BigDecimal：unscaled × 10^-scale。"""

    unscaled: int
    scale: int

    def java_string(self) -> str:
        """BigDecimal#toString。"""
        digits = str(abs(self.unscaled))
        sign = "-" if self.unscaled < 0 else ""
        scale = self.scale
        if scale == 0:
            return sign + digits
        adjusted = -scale + len(digits) - 1
        if scale > 0 and adjusted >= -6:
            pad = scale - len(digits)
            if pad >= 0:
                return sign + "0." + "0" * pad + digits
            return sign + digits[: len(digits) - scale] + "." + digits[len(digits) - scale :]
        text = digits[:1]
        if len(digits) > 1:
            text += "." + digits[1:]
        text += "E"
        if adjusted >= 0:
            text += "+"
        return sign + text + str(adjusted)

    def stripped_plain(self) -> str:
        """NumberUtil.toStr(BigDecimal, true)：stripTrailingZeros().toPlainString()。"""
        if self.unscaled == 0:
            return "0"
        sign = "-" if self.unscaled < 0 else ""
        all_digits = str(abs(self.unscaled))
        digits = all_digits.rstrip("0")
        scale = self.scale - (len(all_digits) - len(digits))
        if scale > MAX_PLAIN_SCALE or -scale > MAX_PLAIN_SCALE:
            return self.java_string()
        if scale <= 0:
            return sign + digits + "0" * -scale
        if scale >= len(digits):
            return sign + "0." + "0" * (scale - len(digits)) + digits
        return sign + digits[: len(digits) - scale] + "." + digits[len(digits) - scale :]

    def truncated(self) -> int:
        """Number#longValue 之前的整数部分：小数向零取整。"""
        if self.scale > 0:
            if self.scale > 5000:
                return 0
            divisor: int = pow(10, self.scale)
            quotient = abs(self.unscaled) // divisor
            return -quotient if self.unscaled < 0 else quotient
        if self.scale < 0:
            # 乘以 10^k，k 不小于 64 时低 64 位恒为 0
            if -self.scale >= 64:
                return 0
            multiplier: int = pow(10, -self.scale)
            return self.unscaled * multiplier
        return self.unscaled


def parse_big_dec(text: str) -> BigDec | None:
    if len(text) > MAX_NUMBER_TEXT:
        return None
    match = _DECIMAL.fullmatch(text)
    if match is None:
        return None
    fraction = match[3] or ""
    unscaled = int(match[2] + fraction)
    if match[1] == "-":
        unscaled = -unscaled
    scale = len(fraction)
    if match[4]:
        exponent = int(match[4])
        if exponent > _MAX_INT32 or exponent < -_MAX_INT32:
            return None
        scale -= exponent
    return BigDec(unscaled, scale)


def wrap_int64(value: int) -> int:
    value &= (1 << 64) - 1
    return value - (1 << 64) if value >= 1 << 63 else value


# ---------- Hutool JSON 写出 ----------

_HUTOOL_ESCAPES = {"\\": "\\\\", '"': '\\"', "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}


def hutool_quote(text: str) -> str:
    """JSONUtil.quote：只转义 `"`、`\\`、\\b \\t \\n \\f \\r，以及 U+0000–U+001F、U+0080–U+00A0、U+2000–U+2010、
    U+2028–U+202F、U+2066–U+206F（\\u 加小写十六进制）；`/` 与 U+007F 不转义，增补平面的字符原样。"""
    parts = ['"']
    for ch in text:
        escape = _HUTOOL_ESCAPES.get(ch)
        if escape is not None:
            parts.append(escape)
            continue
        code = ord(ch)
        if (
            code < 0x20
            or 0x80 <= code <= 0xA0
            or 0x2000 <= code <= 0x2010
            or 0x2028 <= code <= 0x202F
            or 0x2066 <= code <= 0x206F
        ):
            parts.append(f"\\u{code:04x}")
        else:
            parts.append(ch)
    parts.append('"')
    return "".join(parts)


def from_java_value(value: JsonValue) -> HutoolValue:
    """把 Jackson 读到的 Object（`json_value` 的 Java 对象模型）换成 Hutool 写出时的值：Double 按 NumberUtil.toStr
    去掉末尾的 0，非有限值在 Hutool 里抛 JSONException。"""
    if value is None:
        return HutoolValue(Kind.NULL)
    if isinstance(value, bool):
        return HutoolValue(Kind.BOOL, flag=value)
    if isinstance(value, str):
        return HutoolValue(Kind.STRING, text=value)
    if isinstance(value, int):
        return HutoolValue(Kind.INT, text=str(value))
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise json_exception("JSON does not allow non-finite numbers.")
        text = double_text(value)
        if "." in text and "e" not in text and "E" not in text:
            text = text.rstrip("0").removesuffix(".")
        return HutoolValue(Kind.RAW, text=text)
    if isinstance(value, dict):
        result = HutoolValue(Kind.OBJECT)
        for key, item in value.items():
            result.keys.append(key)
            result.items.append(from_java_value(item))
        return result
    return HutoolValue(Kind.ARRAY, items=[from_java_value(item) for item in value])


# ---------- Hutool 取值转换 ----------

# BooleanUtil.TRUE_SET
HUTOOL_TRUE_SET = frozenset({"true", "yes", "y", "t", "ok", "1", "on", "是", "对", "真", "對", "√"})
_HEX = re.compile(r"[+-]?[0-9a-fA-F]+")


def string_to_integer(text: str) -> int | None:
    """NumberUtil.parseInt / parseLong 的常见路径：去空白后取开头的数字（可带正负号与小数部分，小数向零取整），后面的
    内容忽略；以 0x 开头按十六进制；没有数字为 None。Hutool 另外接受千分位逗号、指数等写法，这里不支持。"""
    text = hutool_trim(text)
    if text == "" or len(text) > MAX_NUMBER_TEXT:
        return None
    sign = 1
    body = text
    if body[0] in "+-":
        if body[0] == "-":
            sign = -1
        body = body[1:]
    if len(body) > 2 and body[0] == "0" and body[1] in "xX":
        if _HEX.fullmatch(body[2:]) is None:
            return None
        return sign * int(body[2:], 16)
    end = 0
    while end < len(body) and "0" <= body[end] <= "9":
        end += 1
    if end == 0:
        return None
    return sign * int(body[:end])


# ---------- Hutool Convert.toLocalDateTime ----------

_TIME = re.compile(r"[0-9]{1,2}:[0-9]{1,2}(:[0-9]{1,2})?")
_NORM = re.compile(r"[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}([\t\n\f\r ][0-9]{1,2}:[0-9]{1,2}(:[0-9]{1,2})?(.[0-9]{1,6})?)?")
_ISO = re.compile(
    r"([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})T([0-9]{1,2}):([0-9]{1,2})(?::([0-9]{1,2}))?(?:\.([0-9]{1,6}))?"
)
_NORM_PARTS = re.compile(
    r"([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})"
    r"(?:[\t\n\f\r ]([0-9]{1,2}):([0-9]{1,2})(?::([0-9]{1,2}))?(?:.([0-9]{1,6}))?)?"
)
_DATE_SEPARATORS = str.maketrans({"/": "-", ".": "-", "年": "-", "月": "-"})
_TIME_UNITS = str.maketrans({"时": ":", "分": ":", "秒": ":"})
_INTEGER = re.compile(r"[+-]?[0-9]+")


def _atoi(text: str | None) -> int:
    """Go strconv.Atoi 且忽略错误：不是整数时为 0。"""
    if text is None or _INTEGER.fullmatch(text) is None:
        return 0
    return int(text)


def _ascii_digits(text: str) -> bool:
    return all("0" <= ch <= "9" for ch in text)


def hutool_parse_date(text: str, zone: tzinfo, now: datetime) -> WallClock | None:
    """DateUtil.parse(CharSequence) 再取 zone 的墙上时间。字符串里的时区偏移与 `Z` 被忽略，只取墙上时间（实测 Hutool
    如此）；月、日、时等越界时与 Java 的宽松历法一样向后进位。支持：纯数字（yyyyMMddHHmmss、yyyyMMddHHmmssSSS、
    yyyyMMdd、HHmmss、13 位毫秒时间戳）、HH:mm(:ss)、带 T 的 ISO 形式、yyyy-MM-dd[ HH:mm[:ss[.SSS]]] 及其 `/` `.`
    年月日时分秒写法；RFC 2822 等其它写法按无法解析处理（Java 会解析）。"""
    text = hutool_trim(text).replace("日", "").replace("秒", "")
    if text == "":
        return None

    def date(year: int, month: int, day: int, hour: int, minute: int, second: int, millis: int) -> WallClock:
        return _in_zone(WallClock.normalized(year, month, day, hour, minute, second, millis * 1_000_000), zone)

    if _ascii_digits(text):
        size = len(text)
        if size in (14, 17):
            millis = int(text[14:17]) if size == 17 else 0
            return date(
                int(text[0:4]),
                int(text[4:6]),
                int(text[6:8]),
                int(text[8:10]),
                int(text[10:12]),
                int(text[12:14]),
                millis,
            )
        if size == 8:
            return date(int(text[0:4]), int(text[4:6]), int(text[6:8]), 0, 0, 0, 0)
        if size == 6:
            return date(1970, 1, 1, int(text[0:2]), int(text[2:4]), int(text[4:6]), 0)
        if size == 13:
            seconds, rest = divmod(int(text), 1000)
            return wall_clock_at(seconds, rest * 1_000_000, zone)
        return None
    if _TIME.fullmatch(text):
        parts = text.split(":")
        today = now.astimezone(zone)
        second = _atoi(parts[2]) if len(parts) == 3 else 0
        return date(today.year, today.month, today.day, _atoi(parts[0]), _atoi(parts[1]), second, 0)
    if "T" in text:
        match = _ISO.match(text)
        if match is None:
            return None
        # 毫秒位按数值读取，位数多时进位（".123456Z" 是 123456 毫秒）
        return date(*(_atoi(match[index]) for index in range(1, 8)))
    # normalize：日期与时间只能各一段
    fields = [field for field in (hutool_trim(part) for part in text.split(" ")) if field]
    if not 1 <= len(fields) <= 2:
        return None
    normalized = fields[0].translate(_DATE_SEPARATORS)
    if len(fields) == 2:
        time_part = fields[1].translate(_TIME_UNITS).removesuffix(":").replace(",", ".")
        normalized += " " + time_part
    if _NORM.fullmatch(normalized) is None:
        return None
    match = _NORM_PARTS.match(normalized)
    if match is None:
        return None
    millis = 0
    dot = normalized.find(".")
    if dot > 0 and normalized.count(":") == 2:
        millis = _atoi(normalized[dot + 1 :][:3])
    year, month, day, hour, minute, second = (_atoi(match[index]) for index in range(1, 7))
    return date(year, month, day, hour, minute, second, millis)


# ========== HttpUtil.decodeParamMap ==========


def hutool_decode_param_map(text: str) -> dict[str, str | None]:
    """HttpUtil.decodeParamMap(text, UTF_8)：不把 `+` 当空格，百分号序列非法时原样保留；带 `?` 时只取其后的部分，纯 URL
    为空；`&amp;` 当作 `&`；没有 `=` 的片段值为 None；键重复时后者覆盖。"""
    result: dict[str, str | None] = {}
    if hutool_trim(text) == "":
        return result
    question = text.find("?")
    if question > -1:
        text = text[question + 1 :]
        if hutool_trim(text) == "":
            return result
    elif text.startswith(("http://", "https://")):
        return result

    def add(name: str | None, value: str) -> None:
        if name is not None:
            result[percent_decode(name)] = percent_decode(value)
        else:
            result[percent_decode(value)] = None

    name: str | None = None
    position = 0
    index = 0
    while index < len(text):
        ch = text[index]
        if ch == "=":
            if name is None:
                name = text[position:index]
                position = index + 1
        elif ch == "&":
            add(name, text[position:index])
            name = None
            if index + 4 < len(text) and text[index + 1 : index + 5] == "amp;":
                index += 4
            position = index + 1
        index += 1
    add(name, text[position:])
    return result


def _unhex(code: int) -> int:
    if 0x30 <= code <= 0x39:
        return code - 0x30
    if 0x61 <= code <= 0x66:
        return code - 0x61 + 10
    if 0x41 <= code <= 0x46:
        return code - 0x41 + 10
    return -1


def percent_decode(text: str) -> str:
    """Hutool URLDecoder.decode(text, UTF_8, false)：只解 %XX，`+` 不变，非法序列保持原样；解出的字节按
    new String(bytes, UTF_8) 解码（不完整的多字节序列整体换成一个 U+FFFD）。"""
    if "%" not in text:
        return text
    source = text.encode("utf-8", "surrogatepass")
    data = bytearray()
    index = 0
    while index < len(source):
        byte = source[index]
        if byte == 0x25 and index + 2 < len(source):
            high, low = _unhex(source[index + 1]), _unhex(source[index + 2])
            if high >= 0 and low >= 0:
                data.append(high << 4 | low)
                index += 3
                continue
        data.append(byte)
        index += 1
    return bytes(data).decode("utf-8", "replace")
