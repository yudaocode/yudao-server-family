"""日志请求体的脱敏，对应 ApiAccessLogFilter#sanitizeJson：按 Jackson 2.21.4 的默认配置把 JSON 读成树、递归删除敏感
字段，再紧凑输出（规则与 Go 参照 `go/internal/framework/apilog/json.go` 相同）：

- 只读根值，之后的内容不再解析（FAIL_ON_TRAILING_TOKENS 关闭），但根值是数字或 true/false/null 时后面须是空白；
- 空白只认空格、\\t、\\n、\\r；不认注释、单引号、未加引号的键、尾逗号、前导零、+1、.5、1.、NaN；
- 重复的键保留第一次出现的位置、取最后的值（ObjectNode 用 LinkedHashMap）；
- 整数原样输出（-0 输出 0）；浮点按 double 解析后用 Java Double.toString 的格式输出，溢出为 "Infinity" 字符串；
- 字符串只转义 "、\\ 与小于 0x20 的控制字符，其它字符原样；落单的代理项写成 ?（Java String#getBytes 的替换字符）。
"""

from __future__ import annotations

import codecs
import decimal
import math
import re
import sys
from collections.abc import Collection
from dataclasses import dataclass, field

from app.framework.common.util.text import is_java_identifier_part

_MAX_DEPTH = 1000
_MAX_NUMBER_LEN = 1000
_MAX_NAME_LEN = 50_000
_MAX_STRING_LEN = 20_000_000
_SPACES = " \t\n\r"
_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}
_SIMPLE_ESCAPES = {'"': 0x22, "\\": 0x5C, "/": 0x2F, "b": 0x08, "f": 0x0C, "n": 0x0A, "r": 0x0D, "t": 0x09}
# 字符串里不需要特殊处理的一段字符：引号、反斜杠与控制字符以外
_PLAIN_RUN = re.compile(r'[^"\\\x00-\x1f]+')
_ASTRAL = re.compile(r"[\U00010000-\U0010FFFF]")
_QUOTE_SPECIAL = re.compile(r'["\\\x00-\x1f]')


def _astral_count(text: str) -> int:
    """BMP 以外的字符个数（每个在 Java 里多占一个 UTF-16 码元）。"""
    return 0 if text.isascii() else len(_ASTRAL.findall(text))


def _quote_char(match: re.Match[str]) -> str:
    ch = match.group()
    return _ESCAPES.get(ch) or f"\\u{ord(ch):04X}"


def _replace_per_byte(error: UnicodeError) -> tuple[str, int]:
    """非法 UTF-8 字节逐个替换为 U+FFFD（Java InputStreamReader 读请求体）。"""
    assert isinstance(error, UnicodeDecodeError)
    return "\ufffd", error.start + 1


codecs.register_error("yudao-replace-per-byte", _replace_per_byte)
# Jackson 的嵌套上限是 1000 层，递归解析与输出每层要两三个调用帧；只调高、不调低进程的递归上限
sys.setrecursionlimit(max(sys.getrecursionlimit(), 4 * _MAX_DEPTH + 200))


def quote_json(text: str) -> str:
    """Jackson WriterBasedJsonGenerator 的字符串字面量（含引号）：只转义 "、\\ 与小于 0x20 的控制字符（\\b \\t \\n
    \\f \\r，其余 \\u00XX 大写十六进制），其它字符原样。"""
    return '"' + _QUOTE_SPECIAL.sub(_quote_char, text) + '"'


def double_text(value: float) -> str:
    """Java Double#toString：10^-3 <= |d| < 10^7 用定点小数（至少一位小数），否则用 `d.dddE±n`；数字取能还原该
    double 的最短十进制（最短只有一位时取能还原的两位，如 Double.MIN_VALUE 是 4.9E-324）。JDK 17 的 FloatingDecimal
    个别值不是最短（如 1e23 输出 9.999999999999999E22），这类值与 Java 不同（同 Go 参照）。"""
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    if value == 0:
        return "-0.0" if math.copysign(1.0, value) < 0 else "0.0"
    sign = "-" if value < 0 else ""
    value = abs(value)
    shortest = decimal.Decimal(repr(value)).normalize().as_tuple()
    digits = "".join(map(str, shortest.digits))
    assert isinstance(shortest.exponent, int)
    exponent = shortest.exponent + len(digits) - 1
    if len(digits) == 1:
        two = f"{value:.1e}"
        if float(two) == value:
            mantissa, _, exp_text = two.partition("e")
            digits = mantissa.replace(".", "").rstrip("0") or "0"
            exponent = int(exp_text)
    if 1e-3 <= value < 1e7:
        point = exponent + 1
        if point <= 0:
            int_part, frac_part = "0", "0" * -point + digits
        elif point >= len(digits):
            int_part, frac_part = digits + "0" * (point - len(digits)), "0"
        else:
            int_part, frac_part = digits[:point], digits[point:]
        return f"{sign}{int_part}.{frac_part}"
    return f"{sign}{digits[0]}.{digits[1:] or '0'}E{exponent}"


def utf16_text(units: list[int]) -> str:
    """UTF-16 码元（BMP 以外的字符也可以是一个整数）转字符串，落单的代理项按 Java String#getBytes(UTF-8) 写成 ?。"""
    chars: list[str] = []
    index = 0
    while index < len(units):
        unit = units[index]
        if 0xD800 <= unit <= 0xDBFF and index + 1 < len(units) and 0xDC00 <= units[index + 1] <= 0xDFFF:
            chars.append(chr(0x10000 + ((unit - 0xD800) << 10) + (units[index + 1] - 0xDC00)))
            index += 2
            continue
        chars.append("?" if 0xD800 <= unit <= 0xDFFF else chr(unit))
        index += 1
    return "".join(chars)


class _JsonError(ValueError):
    pass


@dataclass(slots=True)
class _Node:
    # "object"、"array"、"string"，或 "raw"（数字、true、false、null、"Infinity" 等直接输出的文本）
    kind: str
    text: str = ""
    keys: list[str] = field(default_factory=list)
    items: list[_Node] = field(default_factory=list)


class _Parser:
    def __init__(self, text: str) -> None:
        self.src = text
        self.pos = 0
        self.depth = 0

    def skip_space(self) -> bool:
        while self.pos < len(self.src) and self.src[self.pos] in _SPACES:
            self.pos += 1
        return self.pos < len(self.src)

    def peek(self) -> str:
        if not self.skip_space():
            raise _JsonError
        return self.src[self.pos]

    def root(self) -> _Node:
        if not self.skip_space():
            raise _JsonError  # No content to map due to end-of-input
        node = self.value()
        # ReaderBasedJsonParser#_verifyRootSpace：根值是数字、true、false、null 时后面必须是空白或结束
        if node.kind == "raw" and self.pos < len(self.src) and self.src[self.pos] not in _SPACES:
            raise _JsonError
        return node

    def value(self) -> _Node:
        if self.pos >= len(self.src):
            raise _JsonError
        ch = self.src[self.pos]
        if ch == "{":
            return self.object()
        if ch == "[":
            return self.array()
        if ch == '"':
            return _Node("string", self.string(_MAX_STRING_LEN))
        if ch == "t":
            return self.literal("true")
        if ch == "f":
            return self.literal("false")
        if ch == "n":
            return self.literal("null")
        if ch == "-" or "0" <= ch <= "9":
            return self.number()
        raise _JsonError

    def enter(self) -> None:
        self.depth += 1
        if self.depth > _MAX_DEPTH:
            raise _JsonError

    def object(self) -> _Node:
        self.enter()
        self.pos += 1
        node = _Node("object")
        if self.peek() == "}":
            self.pos += 1
            self.depth -= 1
            return node
        index: dict[str, int] = {}
        while True:
            if self.peek() != '"':
                raise _JsonError
            key = self.string(_MAX_NAME_LEN)
            if self.peek() != ":":
                raise _JsonError
            self.pos += 1
            self.peek()
            item = self.value()
            if key in index:
                node.items[index[key]] = item  # LinkedHashMap#put：位置不变，值替换
            else:
                index[key] = len(node.keys)
                node.keys.append(key)
                node.items.append(item)
            separator = self.peek()
            self.pos += 1
            if separator == "}":
                self.depth -= 1
                return node
            if separator != ",":
                raise _JsonError

    def array(self) -> _Node:
        self.enter()
        self.pos += 1
        node = _Node("array")
        if self.peek() == "]":
            self.pos += 1
            self.depth -= 1
            return node
        while True:
            self.peek()
            node.items.append(self.value())
            separator = self.peek()
            self.pos += 1
            if separator == "]":
                self.depth -= 1
                return node
            if separator != ",":
                raise _JsonError

    def literal(self, word: str) -> _Node:
        """true/false/null：之后紧跟 Java 标识符字符时报 Unrecognized token。"""
        end = self.pos + len(word)
        if self.src[self.pos : end] != word:
            raise _JsonError
        if end < len(self.src) and is_java_identifier_part(self.src[end]):
            raise _JsonError
        self.pos = end
        return _Node("raw", word)

    def string(self, limit: int) -> str:
        """字符串字面量。普通字符成段用正则读取（几十 MiB 的请求体不能逐字符循环，否则阻塞事件循环）；转义得到的
        UTF-16 码元攒在 units，遇到普通字符段时先按 utf16_text 配对。普通字符段来自 UTF-8 解码，不含代理项。
        长度（UTF-16 码元数）一超过上限即失败：Jackson 在缓冲增长时校验，结果同样是解析失败。"""
        self.pos += 1
        pieces: list[str] = []
        units: list[int] = []
        length = 0
        src = self.src
        while True:
            run = _PLAIN_RUN.match(src, self.pos)
            if run is not None and run.end() > self.pos:
                text = run.group()
                length += len(text) + _astral_count(text)
                if length > limit:
                    raise _JsonError
                if units:
                    pieces.append(utf16_text(units))
                    units = []
                pieces.append(text)
                self.pos = run.end()
            if self.pos >= len(src):
                raise _JsonError
            ch = src[self.pos]
            self.pos += 1
            if ch == '"':
                if length > limit:
                    raise _JsonError
                if units:
                    pieces.append(utf16_text(units))
                return "".join(pieces)
            if ch < " ":
                raise _JsonError  # 未转义的控制字符
            if self.pos >= len(src):
                raise _JsonError
            escape = src[self.pos]
            self.pos += 1
            if escape in _SIMPLE_ESCAPES:
                units.append(_SIMPLE_ESCAPES[escape])
            elif escape == "u":
                hex_digits = src[self.pos : self.pos + 4]
                if len(hex_digits) != 4 or not all(c in "0123456789abcdefABCDEF" for c in hex_digits):
                    raise _JsonError
                self.pos += 4
                units.append(int(hex_digits, 16))
            else:
                raise _JsonError
            length += 1

    def digits(self) -> int:
        start = self.pos
        while self.pos < len(self.src) and "0" <= self.src[self.pos] <= "9":
            self.pos += 1
        return self.pos - start

    def number(self) -> _Node:
        start = self.pos
        if self.src[self.pos] == "-":
            self.pos += 1
        int_start = self.pos
        int_len = self.digits()
        if int_len == 0 or (int_len > 1 and self.src[int_start] == "0"):
            raise _JsonError
        floating = False
        frac_len = exp_len = 0
        if self.pos < len(self.src) and self.src[self.pos] == ".":
            floating = True
            self.pos += 1
            frac_len = self.digits()
            if frac_len == 0:
                raise _JsonError
        if self.pos < len(self.src) and self.src[self.pos] in "eE":
            floating = True
            self.pos += 1
            if self.pos < len(self.src) and self.src[self.pos] in "+-":
                self.pos += 1
            exp_len = self.digits()
            if exp_len == 0:
                raise _JsonError
        if int_len + frac_len + exp_len > _MAX_NUMBER_LEN:
            raise _JsonError
        literal = self.src[start : self.pos]
        if not floating:
            return _Node("raw", "0" if literal == "-0" else literal)
        value = float(literal)
        if math.isinf(value):
            # Jackson 默认 QUOTE_NON_NUMERIC_NUMBERS：非有限的 double 输出成字符串
            return _Node("raw", '"Infinity"' if value > 0 else '"-Infinity"')
        return _Node("raw", double_text(value))


def _sanitize(node: _Node, keys: Collection[str]) -> None:
    if node.kind == "array":
        for item in node.items:
            _sanitize(item, keys)
    elif node.kind == "object":
        kept = [(key, item) for key, item in zip(node.keys, node.items, strict=True) if key not in keys]
        for _, item in kept:
            _sanitize(item, keys)
        node.keys = [key for key, _ in kept]
        node.items = [item for _, item in kept]


def _write(node: _Node, out: list[str]) -> None:
    if node.kind == "object":
        out.append("{")
        for index, (key, item) in enumerate(zip(node.keys, node.items, strict=True)):
            if index:
                out.append(",")
            out.append(quote_json(key))
            out.append(":")
            _write(item, out)
        out.append("}")
    elif node.kind == "array":
        out.append("[")
        for index, item in enumerate(node.items):
            if index:
                out.append(",")
            _write(item, out)
        out.append("]")
    elif node.kind == "string":
        out.append(quote_json(node.text))
    else:
        out.append(node.text)


def sanitize_json(body: bytes | None, keys: Collection[str]) -> str | None:
    """body 为空或解析失败时返回 None，否则递归删除 keys 里的键后紧凑输出。"""
    if not body:
        return None
    parser = _Parser(body.decode("utf-8", "yudao-replace-per-byte"))
    try:
        root = parser.root()
    except _JsonError:
        return None
    _sanitize(root, keys)
    out: list[str] = []
    _write(root, out)
    return "".join(out)
