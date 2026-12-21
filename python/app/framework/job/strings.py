"""Java String 的行为：UTF-16 下标、`toUpperCase(Locale.US)`、`Integer#parseInt` 与 `StringTokenizer` 等。

Quartz 的解析按 `char`（UTF-16 码元）取下标、截取，越界时抛运行时异常。这里用「每个字符是一个 UTF-16 码元」的
Python `str` 表示 Java String：补充平面的字符拆成代理对（孤立的代理项是合法的 `str` 字符），
`len`、下标与切片就与 Java 的 `length`、`charAt`、`substring` 一致。

本文件按 OpenJDK 17 的可观察行为独立实现（大小写与数字数据来自 `chars.py`），不含 JDK 源码。
"""

import re

from app.framework.job.chars import DIGITS, UPPER_SPECIAL

_INT_MIN = -2147483648
_INT_MAX = 2147483647
_WHITESPACE = re.compile("[ \t]+")


class JavaRuntimeError(Exception):
    """Java 运行时异常（越界、`NumberFormatException` 等），在解析与计算的入口被转成公开异常。"""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


class ParseFailure(Exception):
    """Quartz 的 `ParseException`，`message` 与 Java 相同。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def to_utf16_units(value: str) -> str:
    """把补充平面的字符拆成代理对，返回按 UTF-16 码元逐字符表示的字符串。"""
    if value.isascii():
        return value
    data = value.encode("utf-16-le", "surrogatepass")
    return "".join(chr(int.from_bytes(data[i : i + 2], "little")) for i in range(0, len(data), 2))


def to_upper_case_us(value: str) -> str:
    """`String#toUpperCase(Locale.US)`：逐码点映射（表由 JDK 17.0.17 实跑生成），其余码点不变。

    返回按 UTF-16 码元表示的字符串（见模块说明）。相邻的代理项先合成码点，同 Java 按码点映射。
    """
    if value.isascii():
        return value.upper()
    merged = value.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")
    special = UPPER_SPECIAL
    mapped = "".join(special.get(ord(ch), ch) for ch in merged)
    return to_utf16_units(mapped)


def char_at(value: str, index: int) -> str:
    """`String#charAt`：越界抛 `StringIndexOutOfBoundsException`。"""
    if index < 0 or index >= len(value):
        raise JavaRuntimeError("java.lang.StringIndexOutOfBoundsException")
    return value[index]


def substring(value: str, begin: int, end: int) -> str:
    """`String#substring(begin, end)`：越界抛 `StringIndexOutOfBoundsException`。"""
    if begin < 0 or end > len(value) or begin > end:
        raise JavaRuntimeError("java.lang.StringIndexOutOfBoundsException")
    return value[begin:end]


def trim(value: str) -> str:
    """`String#trim`：去掉首尾不大于 U+0020 的码元。"""
    begin, end = 0, len(value)
    while begin < end and value[begin] <= " ":
        begin += 1
    while end > begin and value[end - 1] <= " ":
        end -= 1
    return value[begin:end]


def tokens_blank(value: str) -> list[str]:
    """`new StringTokenizer(s, " \\t")`：按空格与制表符切分，跳过空串。"""
    return [token for token in _WHITESPACE.split(value) if token]


def tokens_comma(value: str) -> list[str]:
    """`new StringTokenizer(s, ",")`：按逗号切分，跳过空串。"""
    return [token for token in value.split(",") if token]


_LAST_DAY_TOKEN = re.compile("L-[0-9]*W?")


def is_last_day_token(value: str) -> bool:
    """`s.matches("^L-[0-9]*[W]?")`。"""
    return _LAST_DAY_TOKEN.fullmatch(value) is not None


def parse_int(value: str) -> int:
    """`Integer#parseInt(s)`：可带一个正负号，数字按 `Character#digit(char, 10)`（含非 ASCII 的十进制数字）。

    超出 int 范围或格式不对时抛 `NumberFormatException`。
    """
    size = len(value)
    if size == 0:
        raise JavaRuntimeError("java.lang.NumberFormatException")
    negative = False
    index = 0
    limit = -_INT_MAX
    first = value[0]
    if first < "0":
        if first == "-":
            negative = True
            limit = _INT_MIN
        elif first != "+":
            raise JavaRuntimeError("java.lang.NumberFormatException")
        if size == 1:
            raise JavaRuntimeError("java.lang.NumberFormatException")
        index = 1
    multmin = -((-limit) // 10)  # Java 的整数除法向零取整
    result = 0
    while index < size:
        digit = DIGITS.get(ord(value[index]))
        index += 1
        if digit is None or result < multmin:
            raise JavaRuntimeError("java.lang.NumberFormatException")
        result *= 10
        if result < limit + digit:
            raise JavaRuntimeError("java.lang.NumberFormatException")
        result -= digit
    return result if negative else -result


def to_int32(value: int) -> int:
    """Java int 的补码回绕。"""
    return ((value + 0x80000000) & 0xFFFFFFFF) - 0x80000000


def java_mod(a: int, b: int) -> int:
    """Java 的 `%`：结果的符号同被除数。"""
    remainder = abs(a) % abs(b)
    return -remainder if a < 0 else remainder


def java_div(a: int, b: int) -> int:
    """Java 的整数 `/`：向零取整。"""
    quotient = abs(a) // abs(b)
    return -quotient if (a < 0) != (b < 0) else quotient
