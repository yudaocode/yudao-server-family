"""对应 Tika 的 `org.apache.tika.mime.MediaType`：小写的 type/subtype 加按键排序的参数，
相等与排序都按规范化后的字符串。"""

from __future__ import annotations

import re

from .string_utils import java_sort_key

# Java 正则 \s 的字符集合（比 Python 的 \s 窄：不含 \x1c-\x1f、\x85、\xa0 等）
_WS = r" \t\n\x0b\f\r"
# MediaType.VALID_CHARS。Java 源码里的 `\c\(` 是控制字符转义（0x1C），其余字符与 RFC 2045 的 token 排除集一致
_VALID_CHARS = r'([^\x1c()<>@,;:\\"/\[\]?=' + _WS + r"]+)"
_PATTERN = re.compile(
    rf"\A[{_WS}]*{_VALID_CHARS}[{_WS}]*/[{_WS}]*{_VALID_CHARS}[{_WS}]*(\Z|;.*)\Z",
    re.DOTALL | re.ASCII,
)
# 对应 CHARSET_FIRST_PATTERN（TIKA-350：charset 参数写在最前）。Java 源码里的 `[^\c;\s]` 中 `\c;` 是控制字符 `{`，
# 并不排除分号，这里按实际语义还原
_CHARSET_FIRST_PATTERN = re.compile(
    rf"\A[{_WS}]*(charset[{_WS}]*=[{_WS}]*[^{{{_WS}]+)[{_WS}]*;[{_WS}]*{_VALID_CHARS}[{_WS}]*/[{_WS}]*{_VALID_CHARS}"
    rf"[{_WS}]*\Z",
    re.IGNORECASE | re.DOTALL | re.ASCII,
)

# String.trim 去掉的字符：所有不大于空格的字符
_TRIM_CHARS = "".join(chr(c) for c in range(33))
_SIMPLE_NAME = re.compile(r"[-+._0-9a-z]+\Z")
_QUOTE_TRIGGERS = frozenset('()<>@,;:\\"/[]?= \t\n\x0b\f\r')
_ESCAPED = frozenset('()<>@,;:\\"/[]?=')


def _trim(text: str) -> str:
    return text.strip(_TRIM_CHARS)


class MediaType:
    """不可变的媒体类型：`text` 是规范化后的完整字符串（含参数）。"""

    __slots__ = ("params", "semicolon", "slash", "text")

    def __init__(self, text: str, slash: int, semicolon: int, params: dict[str, str] | None = None) -> None:
        self.text = text
        self.slash = slash
        self.semicolon = semicolon
        self.params: dict[str, str] = params or {}

    def __str__(self) -> str:
        return self.text

    def __repr__(self) -> str:
        return f"MediaType({self.text!r})"

    def type_name(self) -> str:
        return self.text[: self.slash]

    def subtype(self) -> str:
        return self.text[self.slash + 1 : self.semicolon]

    def has_parameters(self) -> bool:
        return bool(self.params)

    def base_type(self) -> MediaType | None:
        """对应 getBaseType：去掉参数。"""
        if not self.params:
            return self
        return parse_media_type(self.text[: self.semicolon])

    def equals(self, other: MediaType | None) -> bool:
        return other is not None and self.text == other.text


def new_media_type(type_name: str, subtype: str, params: dict[str, str] | None) -> MediaType:
    """对应 `MediaType(String, String, Map)`：类型名、子类型名去空白并转小写，参数按键排序。"""
    type_name = _trim(type_name).lower()
    subtype = _trim(subtype).lower()
    slash = len(type_name)
    semicolon = slash + 1 + len(subtype)
    if not params:
        return MediaType(f"{type_name}/{subtype}", slash, semicolon)
    sorted_params = {_trim(k).lower(): v for k, v in params.items()}
    parts = [type_name, "/", subtype]
    for key in sorted(sorted_params, key=java_sort_key):
        value = sorted_params[key]
        parts.append(f"; {key}=")
        if any(c in _QUOTE_TRIGGERS for c in value):
            parts.append('"')
            for c in value:
                if c in _ESCAPED:
                    parts.append("\\")
                parts.append(c)
            parts.append('"')
        else:
            parts.append(value)
    return MediaType("".join(parts), slash, semicolon, sorted_params)


def new_media_type_with_params(base: MediaType, params: dict[str, str]) -> MediaType:
    """对应 `MediaType(MediaType, Map)`：在已有类型上并入参数，同名参数以新值为准。"""
    return new_media_type(base.type_name(), base.subtype(), {**base.params, **params})


def _parse_parameters(text: str) -> dict[str, str] | None:
    """对应 MediaType.parseParameters：把 `; k1=v1; k2=v2` 拆成键值对，与 Java 一样不完整处理带引号的分号和等号。"""
    if text == "":
        return None
    params: dict[str, str] = {}
    while text:
        key = text
        value = ""
        semi = text.find(";")
        if semi != -1:
            key = text[:semi]
            text = text[semi + 1 :]
        else:
            text = ""
        eq = key.find("=")
        if eq != -1:
            value = key[eq + 1 :]
            key = key[:eq]
        key = _trim(key)
        if key:
            params[key] = _unquote(_trim(value))
    return params


def _unquote(text: str) -> str:
    while text.startswith(('"', "'")):
        text = text[1:]
    while text.endswith(('"', "'")):
        text = text[:-1]
    return text


def parse_media_type(text: str) -> MediaType | None:
    """对应 MediaType.parse：无法解析时返回 None。"""
    slash = text.find("/")
    if slash == -1:
        return None
    if _SIMPLE_NAME.match(text[:slash]) and _SIMPLE_NAME.match(text[slash + 1 :]):
        return MediaType(text, slash, len(text))
    m = _PATTERN.match(text)
    if m is not None:
        return new_media_type(m.group(1), m.group(2), _parse_parameters(m.group(3)))
    m = _CHARSET_FIRST_PATTERN.match(text)
    if m is not None:
        return new_media_type(m.group(2), m.group(3), _parse_parameters(m.group(1)))
    return None


def _must_parse(text: str) -> MediaType:
    parsed = parse_media_type(text)
    if parsed is None:  # pragma: no cover - 常量必然合法
        raise ValueError(f"filetype: invalid media type {text}")
    return parsed


OCTET_STREAM_TYPE = _must_parse("application/octet-stream")
EMPTY_TYPE = _must_parse("application/x-empty")
TEXT_PLAIN_TYPE = _must_parse("text/plain")
TEXT_HTML_TYPE = _must_parse("text/html")
APPLICATION_XML_TYPE = _must_parse("application/xml")
APPLICATION_ZIP_TYPE = _must_parse("application/zip")
