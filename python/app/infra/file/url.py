"""文件 URL 的编码、解码与去掉查询串，对应 Java HttpUtils#encodeUrlPath、#decodeUrlPath、#removeUrlQuery
与 FileTypeUtils 里用到的 Spring UriUtils#encodePathSegment（用例见 tests/infra/file 的 Java 探针）。"""

from __future__ import annotations

import os
import posixpath

_UPPER_HEX = "0123456789ABCDEF"
# RFC 3986 pchar 里除字母数字外的字符：unreserved 的 `-._~`、sub-delims 与 `:`、`@`
_PATH_SEGMENT_CHARS = frozenset(b"-._~!$&'()*+,;=:@")


class IllegalEscapeError(ValueError):
    """URL 路径里的 `%` 转义不合法（Java IllegalArgumentException，按系统异常）。"""


class FileUrlParseError(ValueError):
    """登记的文件 URL 无法解析（按系统异常）：固定文案，不带原 URL——前端直传后登记的地址可能带预签名查询串或用户
    信息，系统异常会写进应用日志与 API 错误日志。"""

    def __init__(self) -> None:
        super().__init__("文件 URL 无法解析")


def _is_path_segment_byte(byte: int) -> bool:
    return 0x61 <= byte <= 0x7A or 0x41 <= byte <= 0x5A or 0x30 <= byte <= 0x39 or byte in _PATH_SEGMENT_CHARS


def encode_url_path_segment(segment: str) -> str:
    """Spring UriUtils#encodePathSegment（UTF-8）：路径段允许的字符（字母数字与 `-._~!$&'()*+,;=:@`）原样保留，其余按
    UTF-8 字节写成大写的 %XX。落单的代理项按 Java String#getBytes 写成 `?`。"""
    out: list[str] = []
    for byte in segment.encode("utf-8", "replace"):
        if _is_path_segment_byte(byte):
            out.append(chr(byte))
        else:
            out.append("%" + _UPPER_HEX[byte >> 4] + _UPPER_HEX[byte & 0xF])
    return "".join(out)


def encode_url_path(path: str) -> str:
    """HttpUtils#encodeUrlPath：按 `/` 切段（保留空段），逐段编码后再用 `/` 拼回。"""
    if path == "":
        return path
    return "/".join(encode_url_path_segment(segment) for segment in path.split("/"))


def _hex_value(ch: str) -> int | None:
    if "0" <= ch <= "9":
        return ord(ch) - 0x30
    if "a" <= ch <= "f":
        return ord(ch) - 0x61 + 10
    if "A" <= ch <= "F":
        return ord(ch) - 0x41 + 10
    return None


def decode_url_path(path: str) -> str:
    """HttpUtils#decodeUrlPath：`+` 保持字面（先换成 %2B），其余按 java.net.URLDecoder（UTF-8）解码。`%` 之后不足两个
    字符或不是十六进制时抛 IllegalEscapeError；连续的 %XX 合成字节后按 UTF-8 解码，非法序列换成 U+FFFD。"""
    if path == "":
        return path
    out: list[str] = []
    index, length = 0, len(path)
    while index < length:
        if path[index] != "%":
            out.append(path[index])
            index += 1
            continue
        data = bytearray()
        while index + 2 < length and path[index] == "%":
            high, low = _hex_value(path[index + 1]), _hex_value(path[index + 2])
            if high is None or low is None:
                raise IllegalEscapeError("URL 路径里的 % 转义不合法")
            data.append(high << 4 | low)
            index += 3
        if index < length and path[index] == "%":
            raise IllegalEscapeError("URL 路径里的 % 转义不合法")
        out.append(bytes(data).decode("utf-8", "replace"))
    return "".join(out)


def _rebuild_path(path: str) -> str:
    """hutool UrlPath：按 `/` 切段（保留空段与结尾的 `/`），每段解码后按路径段编码；解码失败的段原样保留。"""
    segments = path.split("/")
    for index, segment in enumerate(segments):
        try:
            segments[index] = encode_url_path_segment(decode_url_path(segment))
        except IllegalEscapeError:
            continue
    return "/".join(segments)


# Go unicode.IsSpace：strings.TrimSpace 去掉的字符
_GO_SPACES = frozenset(
    "\t\n\v\f\r \x85\xa0"
    + "".join(chr(code) for code in (0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029, 0x202F, 0x205F, 0x3000))
)


def _go_trim_space(text: str) -> str:
    start, end = 0, len(text)
    while start < end and text[start] in _GO_SPACES:
        start += 1
    while end > start and text[end - 1] in _GO_SPACES:
        end -= 1
    return text[start:end]


def _check_escapes(text: str, *, host: bool = False) -> None:
    """Go net/url unescape 的合法性：`%` 后须是两个十六进制字符；主机里只允许 %25 与非 ASCII 字节的转义，且 ASCII
    字符须是主机名允许的字符。"""
    index = 0
    while index < len(text):
        ch = text[index]
        if ch == "%":
            if index + 2 >= len(text) or _hex_value(text[index + 1]) is None or _hex_value(text[index + 2]) is None:
                raise FileUrlParseError
            if host and (_hex_value(text[index + 1]) or 0) < 8 and text[index : index + 3] != "%25":
                raise FileUrlParseError
            index += 3
            continue
        if host and ord(ch) < 0x80 and not _host_char(ch):
            raise FileUrlParseError
        index += 1


def _host_char(ch: str) -> bool:
    """Go shouldEscape(encodeHost) 为 false 的 ASCII 字符。"""
    return ch.isascii() and (ch.isalnum() or ch in "-._~!$&'()*+,;=:[]<>\"")


def _valid_optional_port(port: str) -> bool:
    if port == "":
        return True
    return port[0] == ":" and all("0" <= ch <= "9" for ch in port[1:])


_USERINFO_CHARS = frozenset("-._:~!$&'()*+,;=%@")


def _parse_authority(authority: str) -> str:
    """Go url.parseAuthority：校验用户信息与主机，返回主机（不带用户信息）。"""
    at = authority.rfind("@")
    host = authority if at < 0 else authority[at + 1 :]
    if at >= 0:
        userinfo = authority[:at]
        if any(not (ch.isascii() and ch.isalnum()) and ch not in _USERINFO_CHARS for ch in userinfo):
            raise FileUrlParseError
        _check_escapes(userinfo)
    if host.startswith("["):
        end = host.rfind("]")
        if end < 0 or not _valid_optional_port(host[end + 1 :]):
            raise FileUrlParseError
        zone = host.find("%25", 0, end)
        if zone >= 0:
            _check_escapes(host[:zone], host=True)
            _check_escapes(host[zone:end])
            _check_escapes(host[end:], host=True)
        else:
            _check_escapes(host, host=True)
    else:
        colon = host.rfind(":")
        if colon >= 0 and not _valid_optional_port(host[colon:]):
            raise FileUrlParseError
        _check_escapes(host, host=True)
    return _unescape(host)


def _unescape(text: str) -> str:
    """%XX 换成字节后按 UTF-8 解码（主机名；调用前已校验转义）。"""
    if "%" not in text:
        return text
    data = bytearray()
    index = 0
    while index < len(text):
        if text[index] == "%":
            data.append(int(text[index + 1 : index + 3], 16))
            index += 3
        else:
            data.extend(text[index].encode("utf-8", "surrogateescape"))
            index += 1
    return bytes(data).decode("utf-8", "surrogateescape")


def _scheme(raw: str) -> tuple[str, str]:
    """Go url.getScheme：字母开头、其后字母数字或 `+-.`，遇到 `:` 为协议；第一个字符就是 `:` 报错。"""
    for index, ch in enumerate(raw):
        if ch.isascii() and ch.isalpha():
            continue
        if ch.isascii() and (ch.isdigit() or ch in "+-."):
            if index == 0:
                return "", raw
            continue
        if ch == ":":
            if index == 0:
                raise FileUrlParseError
            return raw[:index], raw[index + 1 :]
        return "", raw
    return "", raw


def remove_url_query(raw: str) -> str:
    """HttpUtils#removeUrlQuery：不含 `?` 时原样返回；否则重新拼出 `协议://主机[:端口]路径`：协议转小写，用户信息、
    查询串与片段去掉，路径逐段先解码（`+` 保持字面）再按路径段编码。没有协议的相对地址 Java 退回
    `new File(url).toURI()`（拼上进程的工作目录），这里同样拼工作目录后按 file 协议输出。

    地址按 Go net/url 的规则解析（与 Go 参照一致）：含控制字符、不合法的 `%` 转义、端口不是数字、主机含空格、未闭合的
    IPv6 方括号等时抛 FileUrlParseError（按系统异常，python/AGENTS.md 第 13 节）；hutool 对这些输入不抛异常。
    """
    if "?" not in raw:
        return raw
    text, _, fragment = _go_trim_space(raw).partition("#")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        raise FileUrlParseError
    _check_escapes(fragment)
    scheme, rest = _scheme(text)
    scheme = scheme.lower()
    if rest.endswith("?") and rest.count("?") == 1:
        rest = rest[:-1]
    else:
        rest = rest.partition("?")[0]
    opaque = ""
    host = ""
    if not rest.startswith("/"):
        if scheme:
            opaque = rest
        elif ":" in rest.partition("/")[0]:
            raise FileUrlParseError
    if not opaque:
        if (scheme or not rest.startswith("///")) and rest.startswith("//"):
            authority, slash, tail = rest[2:].partition("/")
            host = _parse_authority(authority)
            rest = slash + tail
        _check_escapes(rest)
    if not scheme:
        cwd = os.getcwd()
        return "file:" + _rebuild_path(posixpath.normpath(cwd + "/" + raw))
    path = "/" + opaque if opaque else rest
    prefix = scheme + ":"
    if host or not opaque:
        prefix += "//" + host
    return prefix + _rebuild_path(path)
