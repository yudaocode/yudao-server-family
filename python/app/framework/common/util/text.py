"""与 Java 字符串语义对齐的纯文本工具：空白判定、两种去空白、按 UTF-16 码元计长。"""

from __future__ import annotations

import unicodedata

# Character#isWhitespace 认为不是空白的空格类字符（不换行空格）与 Python isspace 认为是空白的 U+0085
_NOT_WHITESPACE = frozenset(chr(code) for code in (0x00A0, 0x2007, 0x202F, 0x0085))
_CONTROL_WHITESPACE = frozenset("\t\n\u000b\f\r\u001c\u001d\u001e\u001f")


def is_whitespace(ch: str) -> bool:
    """Character#isWhitespace：Unicode 空格分隔符（不含不换行空格）以及 \\t \\n \\u000B \\f \\r \\u001C-\\u001F。"""
    if ch in _CONTROL_WHITESPACE:
        return True
    return ch.isspace() and ch not in _NOT_WHITESPACE


def has_text(value: str | None) -> bool:
    """Spring StringUtils#hasText：含有任一非空白字符。"""
    return value is not None and any(not is_whitespace(ch) for ch in value)


# Hutool 5.8.48 CharUtil#isBlankChar 额外认作空白的字符（BOM、左至右嵌入、NUL、韩文填充符、盲文空白、零宽非连接符、
# 蒙古文元音分隔符）
_EXTRA_BLANK = frozenset(chr(code) for code in (0xFEFF, 0x202A, 0x0000, 0x3164, 0x2800, 0x200C, 0x180E))


def is_blank_char(ch: str) -> bool:
    """Hutool CharUtil#isBlankChar：Character#isWhitespace、Character#isSpaceChar（Zs/Zl/Zp）或上面几个特殊字符。"""
    return is_whitespace(ch) or unicodedata.category(ch) in ("Zs", "Zl", "Zp") or ch in _EXTRA_BLANK


def is_blank(value: str | None) -> bool:
    """Hutool StrUtil#isBlank：null、空串或全部是空白字符（含不换行空格）。"""
    return value is None or all(is_blank_char(ch) for ch in value)


_IDENTIFIER_CATEGORIES = frozenset({"Lu", "Ll", "Lt", "Lm", "Lo", "Nd", "Nl", "Mn", "Mc", "Pc", "Sc", "Cf"})


def is_java_identifier_part(ch: str) -> bool:
    """Character#isJavaIdentifierPart：字母、数字、连接符、货币符号、组合标记、字母型数字（Nl）、格式字符，以及可忽略的
    控制字符（Unicode 分类近似 Java 的 Character 数据）。"""
    code = ord(ch)
    if ch in "$_" or code <= 0x08 or 0x0E <= code <= 0x1B or 0x7F <= code <= 0x9F:
        return True
    return unicodedata.category(ch) in _IDENTIFIER_CATEGORIES


def trim_control(value: str) -> str:
    """String#trim：去掉首尾不大于 U+0020 的字符（ASCII 控制字符与空格）。"""
    start, end = 0, len(value)
    while start < end and value[start] <= " ":
        start += 1
    while end > start and value[end - 1] <= " ":
        end -= 1
    return value[start:end]


def trim_blank(value: str) -> str:
    """Hutool StrUtil#trim：去掉首尾的空白字符（CharUtil#isBlankChar，含不换行空格）。"""
    start, end = 0, len(value)
    while start < end and is_blank_char(value[start]):
        start += 1
    while end > start and is_blank_char(value[end - 1]):
        end -= 1
    return value[start:end]


def is_type_json(value: str) -> bool:
    """Hutool JSONUtil#isTypeJSON（yudao JsonUtils#isJson）：空白串为 false；否则去掉首尾空白（StrUtil#trim）后以 `{`
    开头且 `}` 结尾，或以 `[` 开头且 `]` 结尾。只看首尾字符，不解析内容。"""
    trimmed = trim_blank(value)
    if len(trimmed) < 2:
        return False
    return (trimmed[0], trimmed[-1]) in (("{", "}"), ("[", "]"))


def split_trim(value: str, separator: str) -> list[str]:
    """Hutool StrUtil#splitTrim：按分隔符拆分，各段去掉首尾空白，丢弃空段。"""
    return [part for part in (trim_blank(item) for item in value.split(separator)) if part]


def remove_whitespace(value: str) -> str:
    """Spring StringUtils#trimAllWhitespace：去掉所有空白字符（含中间的）。"""
    return "".join(ch for ch in value if not is_whitespace(ch))


def utf16_length(value: str) -> int:
    """String#length：按 UTF-16 码元计数（增补平面字符算 2）。"""
    if value.isascii():
        return len(value)
    # 编码在 C 里完成：请求体里几十 MiB 的字符串逐字符求和会阻塞事件循环
    return len(value.encode("utf-16-le", "surrogatepass")) // 2
