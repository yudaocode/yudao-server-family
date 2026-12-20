"""`java.net.URI`（JDK 17，RFC 2396 + RFC 2732 变体）的解析，只保留 Tika 用到的结果。

`MimeTypes.detect` 会先 `new URI(resourceName)`，成功时取 scheme 与解码后的 path 的最后一段作为文件名，失败
（`URISyntaxException`）时直接用原字符串。因此「含空格、反斜杠、%、# 的名字」的行为与普通路径不同。输入按
UTF-16 码元处理。
"""

from __future__ import annotations

import ipaddress
import unicodedata
from dataclasses import dataclass

from .string_utils import from_utf16_units, utf16_units

_MARK = "-_.!~*'()"
_RESERVED = ";/?:@&=+$,[]"
_DASH_DOT = "-."
_PCHAR = ":@&=+$,"
_USER_INFO = ";:&=+$,"
_REG_NAME = "$,;:@&=+"
_SERVER_ONLY = ":@[]"

_HEX = frozenset(b"0123456789abcdefABCDEF")
_SPACE_CATEGORIES = frozenset({"Zs", "Zl", "Zp"})


@dataclass
class UriResult:
    """一次成功解析的结果。"""

    scheme: str = ""
    has_scheme: bool = False
    # 已按 UTF-8 解码的 path（getPath）；不透明 URI（如 `a:b.png`）没有 path
    path: str = ""
    has_path: bool = False


class _CharSet:
    """字符集：基础字符串（另含所有 ASCII 字母数字），加上是否允许 %XX 转义与非 ASCII 的「other」字符。"""

    __slots__ = ("chars", "escaped")

    def __init__(self, chars: str, escaped: bool) -> None:
        self.chars = frozenset(ord(c) for c in chars)
        self.escaped = escaped

    def matches(self, c: int) -> bool:
        return c < 128 and (_is_ascii_alnum(c) or c in self.chars)


_URIC = _CharSet(_RESERVED + _MARK, True)
_PATH = _CharSet(_PCHAR + _MARK + ";/", True)
_REG_NAME_SET = _CharSet(_REG_NAME + _MARK, True)
_USER_INFO_SET = _CharSet(_USER_INFO + _MARK, True)
_SERVER = _CharSet(_USER_INFO + _MARK + _DASH_DOT + _SERVER_ONLY, True)
# 带 `]` 的 IPv6 字面量允许 `%` 作为 scope id 的分隔符
_SERVER_PERCENT = _CharSet(_USER_INFO + _MARK + _DASH_DOT + _SERVER_ONLY + "%", True)
_SCHEME_EXTRA = frozenset(ord(c) for c in "+-.")


def _is_ascii_alnum(c: int) -> bool:
    return 0x30 <= c <= 0x39 or 0x61 <= c <= 0x7A or 0x41 <= c <= 0x5A


def _is_java_space_char(c: int) -> bool:
    return unicodedata.category(chr(c)) in _SPACE_CATEGORIES


def _is_iso_control(c: int) -> bool:
    return c <= 0x1F or 0x7F <= c <= 0x9F


class _Parser:
    """对应 java.net.URI.Parser。"""

    def __init__(self, text: str) -> None:
        self.units = utf16_units(text)
        self.n = len(self.units)

    def at(self, start: int, end: int, c: str) -> bool:
        return start < end and self.units[start] == ord(c)

    def _scan_escape(self, start: int, n: int, first: int) -> tuple[int, bool]:
        """对应 Parser.scanEscape：返回转义序列结束位置；`%` 后不是两位十六进制时 URI 非法。"""
        if first == 0x25:
            if start + 3 <= n and self.units[start + 1] in _HEX and self.units[start + 2] in _HEX:
                return start + 3, True
            return start, False
        if first > 128 and not _is_java_space_char(first) and not _is_iso_control(first):
            return start + 1, True
        return start, True

    def _scan_set(self, start: int, n: int, char_set: _CharSet) -> tuple[int, bool]:
        """对应 Parser.scan(start, n, lowMask, highMask)：返回第一个不属于字符集的位置，非法转义时 ok 为假。"""
        i = start
        while i < n:
            c = self.units[i]
            if char_set.matches(c):
                i += 1
                continue
            if char_set.escaped:
                q, ok = self._scan_escape(i, n, c)
                if not ok:
                    return i, False
                if q > i:
                    i = q
                    continue
            break
        return i, True

    def check_chars(self, start: int, end: int, char_set: _CharSet) -> bool:
        """对应 Parser.checkChars：区间内全部字符属于字符集。"""
        q, ok = self._scan_set(start, end, char_set)
        return ok and q >= end

    def scan_stop(self, start: int, end: int, stop: str) -> int:
        """对应 Parser.scan(start, end, stop)：扫到 stop 中任一字符或结尾。"""
        stops = {ord(c) for c in stop}
        i = start
        while i < end and self.units[i] not in stops:
            i += 1
        return i

    def parse(self, result: UriResult) -> bool:
        """对应 `new URI(s)`：成功返回 True；URISyntaxException 的情形返回 False。"""
        units, n = self.units, self.n
        # scan(0, n, "/?#", ":")：先遇到 / ? # 返回 -1，遇到 : 停下
        colon = 0
        while colon < n:
            c = units[colon]
            if c in (0x2F, 0x3F, 0x23):
                colon = -1
                break
            if c == 0x3A:
                break
            colon += 1
        if colon >= 0 and self.at(colon, n, ":"):
            if colon == 0:
                return False
            first = units[0]
            if not (0x61 <= first <= 0x7A or 0x41 <= first <= 0x5A):
                return False
            for c in units[1:colon]:
                if not _is_ascii_alnum(c) and c not in _SCHEME_EXTRA:
                    return False
            result.scheme = from_utf16_units(units[:colon])
            result.has_scheme = True
            pos = colon + 1
            if self.at(pos, n, "/"):
                pos, ok = self._parse_hierarchical(pos, n, result)
                if not ok:
                    return False
            else:
                # 不透明 URI：scheme-specific part 必须非空，且没有 path
                q = self.scan_stop(pos, n, "#")
                if q <= pos or not self.check_chars(pos, q, _URIC):
                    return False
                pos = q
        else:
            pos, ok = self._parse_hierarchical(0, n, result)
            if not ok:
                return False
        if self.at(pos, n, "#"):
            if not self.check_chars(pos + 1, n, _URIC):
                return False
            pos = n
        return pos >= n

    def _parse_hierarchical(self, start: int, n: int, result: UriResult) -> tuple[int, bool]:
        """对应 Parser.parseHierarchical：`[//authority]path[?query]`。"""
        pos = start
        if self.at(pos, n, "/") and self.at(pos + 1, n, "/"):
            pos += 2
            q = self.scan_stop(pos, n, "/?#")
            if q > pos:
                if not self._parse_authority(pos, q):
                    return pos, False
                pos = q
            elif q >= n:
                return pos, False
            # 否则允许空 authority 后跟非空 path、query 或 fragment
        q = self.scan_stop(pos, n, "?#")
        if not self.check_chars(pos, q, _PATH):
            return pos, False
        result.path = decode_uri_path(self.units[pos:q])
        result.has_path = True
        pos = q
        if self.at(pos, n, "?"):
            pos += 1
            q = self.scan_stop(pos, n, "#")
            if not self.check_chars(pos, q, _URIC):
                return pos, False
            pos = q
        return pos, True

    def _parse_authority(self, start: int, n: int) -> bool:
        """对应 Parser.parseAuthority：authority 既可以是 server 也可以是 registry 形式，
        只要字符合法且（含 `[` 时）IPv6 字面量正确即可。"""
        server_set = _SERVER
        if 0x5D in self.units[start:n]:
            server_set = _SERVER_PERCENT
        q, ok = self._scan_set(start, n, server_set)
        server_chars = ok and q == n
        q, ok = self._scan_set(start, n, _REG_NAME_SET)
        if ok and q == n:
            return True
        if not server_chars:
            return False
        return _valid_bracket_server(from_utf16_units(self.units[start:n]))


def _valid_bracket_server(auth: str) -> bool:
    """校验含 IPv6 字面量的 server 形式：`[userinfo@][ipv6][:port]`。"""
    at = auth.rfind("@")
    if at >= 0:
        auth = auth[at + 1 :]
    if not auth.startswith("["):
        return False
    end = auth.find("]")
    if end < 2:
        return False
    host = auth[1:end]
    pct = host.find("%")
    if pct >= 0:
        if pct + 1 == len(host):
            return False
        host = host[:pct]
    try:
        ipaddress.IPv6Address(host)
    except ValueError:
        return False
    rest = auth[end + 1 :]
    if rest == "":
        return True
    if rest[0] != ":":
        return False
    return all("0" <= c <= "9" for c in rest[1:])


def decode_uri_path(units: tuple[int, ...]) -> str:
    """对应 URI.decode：把 %XX 按 UTF-8 解码，非法序列换成 U+FFFD。"""
    text = from_utf16_units(units)
    if "%" not in text:
        return text
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] != "%":
            j = text.find("%", i)
            j = n if j == -1 else j
            out.append(text[i:j])
            i = j
            continue
        raw = bytearray()
        while i + 2 < n and text[i] == "%":
            raw.append(int(text[i + 1 : i + 3], 16))
            i += 3
        if raw:
            out.append(raw.decode("utf-8", "replace"))
        else:
            # 解析阶段已保证 `%` 后是两位十六进制；防御性地原样保留，避免死循环
            out.append("%")
            i += 1
    return "".join(out)


def parse_uri(text: str) -> UriResult | None:
    """对应 `new URI(s)`，成功返回解析结果；URISyntaxException 的情形返回 None。"""
    result = UriResult()
    return result if _Parser(text).parse(result) else None
