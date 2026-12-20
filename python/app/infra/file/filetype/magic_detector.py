"""对应 Tika 的 `MagicDetector`：在字节流的偏移区间里查找固定字节、带掩码的字节或正则。"""

from __future__ import annotations

from .media_type import MediaType
from .regex_utils import JavaRegex, compile_lookingat
from .string_utils import from_utf16_units, utf16_units

# 对应 MagicDetector 里正则类型固定读取的窗口大小（8KB）
REGEX_MAGIC_LENGTH = 8 * 1024
_DIGITS = "0123456789"


class MagicDetector:
    """pattern 先按 mask 取位，长度取 pattern 与 mask 的较大者；正则类型固定读 8KB 窗口。"""

    __slots__ = (
        "ignore_case",
        "is_regex",
        "length",
        "mask",
        "offset_begin",
        "offset_end",
        "pattern",
        "pattern_length",
        "plain",
        "regex",
        "span",
        "type",
    )

    def __init__(
        self,
        media_type: MediaType | None,
        pattern: bytes | None,
        mask: bytes | None,
        is_regex: bool,
        ignore_case: bool,
        begin: int,
        end: int,
    ) -> None:
        if media_type is None:
            raise ValueError("filetype: Matching media type is null")
        if pattern is None:
            raise ValueError("filetype: Magic match pattern is null")
        if begin < 0 or end < begin:
            raise ValueError(f"filetype: Invalid offset range: [{begin},{end}]")
        mask = mask or b""
        self.type = media_type
        self.is_regex = is_regex
        self.ignore_case = ignore_case
        self.offset_begin = begin
        self.offset_end = end
        self.span = end - begin
        self.pattern_length = max(len(pattern), len(mask))
        self.length = REGEX_MAGIC_LENGTH if is_regex else self.pattern_length
        self.mask = (mask + b"\xff" * self.pattern_length)[: self.pattern_length]
        padded = pattern.ljust(self.pattern_length, b"\x00")
        self.pattern = bytes(p & m for p, m in zip(padded, self.mask, strict=True))
        # 掩码全为 0xFF 时可以直接做字节串比较
        self.plain = all(m == 0xFF for m in self.mask)
        self.regex: JavaRegex | None = None
        if is_regex:
            # Java 里是 new String(pattern, UTF_8)；非法字节按替换字符处理
            self.regex = compile_lookingat(self.pattern.decode("utf-8", "replace"))

    def get_length(self) -> int:
        return self.pattern_length

    def matches(self, data: bytes) -> bool:
        """对应 MagicDetector.detect 返回非 octet-stream：data 是 magic 头部（最多 64KB）。

        与 Java 一样，缓冲区按「窗口 + 偏移区间」分配并以 0 补齐，正则会在补齐的 0 上继续匹配。"""
        begin = self.offset_begin
        if len(data) < begin:
            return False
        if self.regex is not None:
            return self._match_regex(data)
        length = self.length
        span = self.span
        if len(data) - begin < length:
            return False
        if span == 0:
            window = data[begin : begin + length]
            if self.plain:
                return (window.lower() if self.ignore_case else window) == self.pattern
            return self._match_masked(window, 0)
        buf = data[begin : begin + length + span]
        if len(buf) < length + span:
            buf = buf.ljust(length + span, b"\x00")
        if self.plain:
            if self.ignore_case:
                buf = buf.lower()
            return self.pattern in buf
        return self._match_masked(buf, span)

    def _match_masked(self, buf: bytes, span: int) -> bool:
        """逐字节按掩码（与可选的大小写折叠）比较。Java 的字节是有符号的，但与掩码相与再比较，结果与无符号一致。"""
        pattern, mask, length = self.pattern, self.mask, self.length
        for i in range(span + 1):
            for j in range(length):
                masked = buf[i + j] & mask[j]
                if self.ignore_case and 0x41 <= masked <= 0x5A:
                    masked += 0x20
                if masked != pattern[j]:
                    break
            else:
                return True
        return False

    def _match_regex(self, data: bytes) -> bool:
        """对应 Java 的 ISO_8859_1 解码加 `region(i, length + i).lookingAt()`：每个字节当作一个 Latin-1 字符。"""
        regex = self.regex
        assert regex is not None
        begin, span, length = self.offset_begin, self.span, self.length
        buf = data[begin : begin + length + span]
        if len(buf) < length + span:
            buf = buf.ljust(length + span, b"\x00")
        text = buf.decode("latin-1")
        pattern = regex.pattern
        if span == 0:
            return pattern.match(text, 0, length) is not None
        if regex.inner_anchor:
            return any(pattern.match(text[i : i + length]) is not None for i in range(span + 1))
        if regex.end_sensitive:
            return any(pattern.match(text, i, i + length) is not None for i in range(span + 1))
        # 不依赖区域末尾的正则：先用 search 在整段缓冲区里定位候选起点，再按区域逐个确认
        pos = 0
        while pos <= span:
            m = pattern.search(text, pos)
            if m is None or m.start() > span:
                return False
            i = m.start()
            if pattern.match(text, i, i + length) is not None:
                return True
            pos = i + 1
        return False


def parse_magic_detector(
    media_type: MediaType, kind: str, offset: str | None, value: str | None, mask: str | None
) -> MagicDetector:
    """对应 MagicDetector.parse：offset 形如 `0` 或 `0:8192`，value 与 mask 按 type 解码。"""
    start = end = 0
    if offset is not None:
        colon = offset.find(":")
        if colon == -1:
            start = end = _parse_int(offset, 10)
        else:
            start = _parse_int(offset[:colon], 10)
            end = _parse_int(offset[colon + 1 :], 10)
    pattern = decode_magic_value(value, kind)
    mask_bytes = decode_magic_value(mask, kind) if mask is not None else None
    return MagicDetector(media_type, pattern, mask_bytes, kind == "regex", kind == "stringignorecase", start, end)


def _parse_int(text: str, radix: int) -> int:
    """对应 Go `strconv.ParseInt` 的严格写法：只认 ASCII 数字（可带符号）。"""
    body = text[1:] if text[:1] in "+-" else text
    valid = "0123456789abcdefABCDEF"[: 10 if radix <= 10 else 22]
    if not body or any(c not in valid for c in body):
        raise ValueError(f"filetype: invalid number {text!r}")
    return int(text, radix)


def decode_magic_value(value: str | None, kind: str) -> bytes | None:
    """对应 MagicDetector.decodeValue：按类型把 XML 里的文本值解码成字节。值或类型缺失时返回 None（由构造器报错）。"""
    if value is None:
        return None
    tmp, radix = value, 8
    if value.startswith("0x"):
        tmp, radix = value[2:], 16
    if kind in ("string", "regex", "unicodeLE", "unicodeBE"):
        return _decode_magic_string(value, kind)
    if kind == "stringignorecase":
        return _decode_magic_string(value.lower(), kind)
    if kind == "byte":
        return tmp.encode("utf-8")
    if kind in ("host16", "little16"):
        i = _parse_int(tmp, radix)
        return bytes([i & 0xFF, (i >> 8) & 0xFF])
    if kind == "big16":
        i = _parse_int(tmp, radix)
        return bytes([(i >> 8) & 0xFF, i & 0xFF])
    if kind in ("host32", "little32"):
        i = _parse_int(tmp, radix)
        return bytes([i & 0xFF, (i >> 8) & 0xFF, (i >> 16) & 0xFF, (i >> 24) & 0xFF])
    if kind == "big32":
        i = _parse_int(tmp, radix)
        return bytes([(i >> 24) & 0xFF, (i >> 16) & 0xFF, (i >> 8) & 0xFF, i & 0xFF])
    return None


def _decode_magic_string(value: str, kind: str) -> bytes:
    """对应 MagicDetector.decodeString：支持 `0x` 十六进制串，以及 `\\\\`、`\\xHH`、`\\r`、`\\n` 和八进制转义；
    其它反斜杠序列按 Java 原实现处理（例如 `\\t` 会得到一个 0 字节再接字母 t）。"""
    if value.startswith("0x"):
        count = (len(value) - 2) // 2
        return bytes(_parse_int(value[2 + i * 2 : 4 + i * 2], 16) & 0xFF for i in range(count))
    u = utf16_units(value)
    chars: list[int] = []
    i = 0
    while i < len(u):
        if u[i] != 0x5C:
            chars.append(u[i])
            i += 1
            continue
        if i + 1 >= len(u):
            raise ValueError("filetype: magic 值以反斜杠结尾")
        nxt = u[i + 1]
        if nxt == 0x5C:
            chars.append(0x5C)
            i += 2
        elif nxt == ord("x"):
            if i + 4 > len(u):
                raise ValueError("filetype: magic 值的 \\x 转义不完整")
            chars.append(_parse_int(from_utf16_units(u[i + 2 : i + 4]), 16))
            i += 4
        elif nxt == ord("r"):
            chars.append(0x0D)
            i += 2
        elif nxt == ord("n"):
            chars.append(0x0A)
            i += 2
        else:
            j = i + 1
            while j < i + 4 and j < len(u) and chr(u[j]).isdecimal():
                j += 1
            digits = from_utf16_units(u[i + 1 : j])
            # Short.decode("0" + digits)：八进制，取低 8 位；出现 8、9 或非 ASCII 数字时 Java 抛 NumberFormatException
            if any(c not in "01234567" for c in digits):
                raise ValueError(f"filetype: 非法的八进制转义 {digits!r}")
            n = int(digits or "0", 8)
            signed = n & 0xFF
            if signed >= 0x80:
                signed -= 0x100
            chars.append(signed & 0xFFFF)
            i = j
    if kind == "unicodeLE":
        return b"".join(bytes([c & 0xFF, (c >> 8) & 0xFF]) for c in chars)
    if kind == "unicodeBE":
        return b"".join(bytes([(c >> 8) & 0xFF, c & 0xFF]) for c in chars)
    return bytes(c & 0xFF for c in chars)
