"""Java `String` 行为的小工具：UTF-16 码元长度与比较、hutool `StrUtil.isBlank`、忽略大小写的区域匹配。

Python 字符串按码点存储且允许孤立代理项，与 Java 的 UTF-16 字符串只在「补充平面字符占两个码元」上不同，
需要按码元计数或比较的地方（扩展名长度、排序、URI 解析）统一经过这里。
"""

from __future__ import annotations

import struct
import unicodedata

# hutool CharUtil.isBlankChar 在 Character.isWhitespace、Character.isSpaceChar 之外额外认的字符
_EXTRA_BLANK = frozenset({"\ufeff", "\u202a", "\u0000", "\u3164", "\u2800", "\u200c", "\u180e"})
# Java Character.isWhitespace 里不属于空格分隔符类别、但算空白的控制字符
_CONTROL_WHITESPACE = frozenset("\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f")
_SPACE_CATEGORIES = frozenset({"Zs", "Zl", "Zp"})


def utf16_units(text: str) -> tuple[int, ...]:
    """字符串的 UTF-16 码元序列（孤立代理项原样保留，与 Java 一致）。"""
    raw = text.encode("utf-16-le", "surrogatepass")
    return struct.unpack(f"<{len(raw) // 2}H", raw)


def from_utf16_units(units: tuple[int, ...] | list[int]) -> str:
    """UTF-16 码元序列还原为字符串（成对的代理项合成一个码点，孤立的保留）。"""
    raw = struct.pack(f"<{len(units)}H", *units)
    return raw.decode("utf-16-le", "surrogatepass")


def java_length(text: str) -> int:
    """对应 `String.length()`：UTF-16 码元个数。"""
    if text.isascii():
        return len(text)
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def java_sort_key(text: str) -> bytes:
    """`String.compareTo` 的排序键：UTF-16 码元字典序等价于大端 UTF-16 字节序。"""
    return text.encode("utf-16-be", "surrogatepass")


def java_compare(a: str, b: str) -> int:
    """对应 `String.compareTo` 的符号（负、零、正）。"""
    if a.isascii() and b.isascii():
        return (a > b) - (a < b)
    ka, kb = java_sort_key(a), java_sort_key(b)
    return (ka > kb) - (ka < kb)


def is_blank_char(ch: str) -> bool:
    """对应 hutool `CharUtil.isBlankChar`。"""
    return ch in _EXTRA_BLANK or ch in _CONTROL_WHITESPACE or unicodedata.category(ch) in _SPACE_CATEGORIES


def is_blank(text: str) -> bool:
    """对应 hutool `StrUtil.isBlank`（5.8.x）：空串或全部是空白字符。"""
    return all(is_blank_char(ch) for ch in text)


def _upper(ch: str) -> str:
    """近似 `Character.toUpperCase(char)`：只取单字符的结果。"""
    up = ch.upper()
    return up if len(up) == 1 else ch


def _lower(ch: str) -> str:
    """近似 `Character.toLowerCase(char)`：只取单字符的结果。"""
    low = ch.lower()
    return low if len(low) == 1 else ch


def region_matches_ignore_case(text: str, offset: int, other: str) -> bool:
    """对应 `String.regionMatches(true, offset, other, 0, other.length())`：逐字符先比大写再比小写。"""
    if offset < 0 or offset + len(other) > len(text):
        return False
    for i, c2 in enumerate(other):
        c1 = text[offset + i]
        if c1 == c2:
            continue
        u1, u2 = _upper(c1), _upper(c2)
        if u1 == u2 or _lower(u1) == _lower(u2):
            continue
        return False
    return True


def contains_ignore_case(text: str, needle: str) -> bool:
    """对应 hutool `StrUtil.containsIgnoreCase`。"""
    return any(region_matches_ignore_case(text, i, needle) for i in range(len(text) - len(needle) + 1))


def ends_with_ignore_case(text: str, suffix: str) -> bool:
    """对应 hutool `StrUtil.endWithIgnoreCase`。"""
    return region_matches_ignore_case(text, len(text) - len(suffix), suffix)
