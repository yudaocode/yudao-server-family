"""Java 的文本转整数规则：

- hutool_int：hutool 5.8.48 的 `Convert.convert(Integer.class, 文本)`，字典值转字段与存储配置的 Integer 字段共用；
- big_decimal_int：`new BigDecimal(文本)` 的 intValue、longValue，Fesod 用它把文本单元格转成 Long 字段。

两者超出范围时都取低位，这里只计算影响低位的数字，超长数字与超大指数也是线性时间。期望值见
`tests/framework/fixtures/java_integer_samples.tsv`（固定 Java 的依赖实跑）。
"""

from __future__ import annotations

import unicodedata

_INT_MIN, _INT_MAX = -(2**31), 2**31 - 1


class NumberFormatError(ValueError):
    """Java NumberFormatException（按系统异常）。只用固定文案：原值可能是凭据。"""

    def __init__(self) -> None:
        super().__init__("NumberFormatException")


def big_decimal_int(text: str, bits: int) -> int:
    """`new BigDecimal(text)` 的 intValue（bits 为 32）或 longValue（64）：小数向零截断，超出范围取低位。"""
    negative = text[:1] == "-"
    unsigned = text[1:] if text[:1] in ("+", "-") else text
    mantissa, mark, exponent = unsigned.replace("E", "e").partition("e")
    whole, _, fraction = mantissa.partition(".")
    digits = _decimal_digits(whole + fraction)
    if not digits:
        raise NumberFormatError
    scale = len(fraction) - (_big_decimal_exponent(exponent) if mark else 0)
    if not _INT_MIN <= scale <= _INT_MAX:
        raise NumberFormatError
    if scale > 0:
        digits = digits[:-scale]
    elif scale <= -bits:
        digits = ""  # 10^bits 是 2^bits 的倍数，低位全是 0
    else:
        digits += "0" * -scale
    return _signed_low_bits(digits, negative, bits)


def _big_decimal_exponent(text: str) -> int:
    """BigDecimal#parseExp：去掉前导零后最多 10 位，并且在 int 范围内。"""
    digits = _decimal_digits(text[1:] if text[:1] in ("+", "-") else text)
    if not digits:
        raise NumberFormatError
    digits = digits.lstrip("0")
    if len(digits) > 10:
        raise NumberFormatError
    value = int(digits or "0")
    if text[:1] == "-":
        value = -value
    if not _INT_MIN <= value <= _INT_MAX:
        raise NumberFormatError
    return value


def hutool_int(text: str) -> int | None:
    """去掉首尾空白，为空时是 None；再去掉末尾的一个类型后缀（d、l、f，不分大小写）。`0x` 开头按十六进制，含 e、E
    报错，其余按 DecimalFormat 取开头的数字（`1abc` 为 1、`1,000` 为 1000），小数截断，超出范围取低 32 位。"""
    text = hutool_trim(text)
    if text == "":
        return None
    if len(text) > 1 and text[-1] in "dDlLfF":
        text = text[:-1]
    if text[:2] in ("0x", "0X"):
        return _hex_int(text[2:])
    if "e" in text or "E" in text:
        raise NumberFormatError
    return _decimal_format_int(text.removeprefix("+"))


def _decimal_format_int(text: str) -> int:
    """DecimalFormat#parse（结果为 BigDecimal）后取 intValue：可选的 `-`，数字（可夹 `,` 分组），可选的 `.` 与小数，
    后面的内容忽略；一个数字都没有时报错。NaN 为 0，∞ 取边界。"""
    if text.startswith("NaN"):
        return 0
    negative = text[:1] == "-"
    if negative:
        text = text[1:]
    if text.startswith("∞"):
        return _INT_MIN if negative else _INT_MAX
    digits: list[str] = []
    seen_digit = seen_point = False
    for ch in text:
        digit = _decimal_digits(ch)
        if digit is not None:
            seen_digit = True
            if not seen_point:
                digits.append(digit)
        elif ch == "." and not seen_point:
            seen_point = True
        elif ch != "," or seen_point:
            break
    if not seen_digit:
        raise NumberFormatError
    return _signed_low_bits("".join(digits), negative, 32)


# 全角拉丁字母 Ａ-Ｆ、ａ-ｆ（Character.digit 按 radix 16 认作 10-15）
_FULLWIDTH_HEX = {chr(0xFF21 + i): 10 + i for i in range(6)} | {chr(0xFF41 + i): 10 + i for i in range(6)}


def _hex_int(text: str) -> int:
    """Integer.parseInt(text, 16)：可带一个正负号，数字是十六进制（含全角字母数字），超出范围失败。"""
    negative = text[:1] == "-"
    if text[:1] in ("+", "-"):
        text = text[1:]
    if not text:
        raise NumberFormatError
    limit = -_INT_MIN if negative else _INT_MAX
    value = 0
    for ch in text:
        digit = _decimal_digits(ch)
        if digit is not None:
            value = value * 16 + int(digit)
        elif ch in "abcdefABCDEF":
            value = value * 16 + int(ch, 16)
        elif ch in _FULLWIDTH_HEX:
            value = value * 16 + _FULLWIDTH_HEX[ch]
        else:
            raise NumberFormatError
        if value > limit:
            raise NumberFormatError
    return -value if negative else value


def _decimal_digits(text: str) -> str | None:
    """Character#isDigit：BMP 内的 Unicode 十进制数字，换成 ASCII；含有其他字符时为 None。"""
    if text.isascii():
        return text if text == "" or text.isdecimal() else None
    if not text.isdecimal() or max(text) > "\uffff":
        return None
    return "".join(str(unicodedata.decimal(ch)) for ch in text)


def _signed_low_bits(digits: str, negative: bool, bits: int) -> int:
    """整数的低 bits 位（补码）：10^bits 是 2^bits 的倍数，只有最后 bits 个十进制数字影响结果。"""
    number = int(digits[-bits:] or "0")
    number = (-number if negative else number) & ((1 << bits) - 1)
    return number - (1 << bits) if number >> (bits - 1) else number


# hutool CharUtil.isBlankChar 在 Character#isWhitespace、#isSpaceChar 之外另认的字符
_HUTOOL_BLANK = frozenset(
    "\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f\x00"
    + "".join(chr(code) for code in (0xFEFF, 0x202A, 0x3164, 0x2800, 0x200C, 0x180E))
)


def _hutool_blank(ch: str) -> bool:
    return ch in _HUTOOL_BLANK or unicodedata.category(ch) in ("Zs", "Zl", "Zp")


def hutool_trim(text: str) -> str:
    """hutool StrUtil.trim：去掉首尾的空白字符（CharUtil.isBlankChar）。"""
    start, end = 0, len(text)
    while start < end and _hutool_blank(text[start]):
        start += 1
    while end > start and _hutool_blank(text[end - 1]):
        end -= 1
    return text[start:end]
