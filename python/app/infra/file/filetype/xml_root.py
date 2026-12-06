"""对应 Tika 的 `XmlRootExtractor`：取 XML 文档根元素的 (命名空间, 本地名)。

Java 用 JDK 内置的 Xerces SAX 解析器（开启命名空间、实体解析器返回空），读到第一个 startElement 就中止。解析器在序言里
遇到任何致命错误（格式错误的声明、序言里的文本、未绑定的前缀、重复属性等）都不会产生根元素，结果为空。

Python 的标准库没有等价的「读到根元素就停」的解析器，这里手写序言与根元素起始标签的解析（移植自 Go 参照），错误条件按
Xerces 的行为取舍；字符集处理：BOM、无 BOM 的 UTF-16、`encoding` 声明对 UTF-8 与单字节编码的区分。
"""

from __future__ import annotations

import codecs
import re
from bisect import bisect_right
from typing import NamedTuple

from . import xmlchar_table as xc

_SPACES = frozenset(" \t\r\n")
_DECL_ENCODING_PEEK = re.compile(
    rb"\A<\?xml[ \t\r\n]+version[ \t\r\n]*=[ \t\r\n]*(?:\"[^\"]*\"|'[^']*')[ \t\r\n]+encoding[ \t\r\n]*=[ \t\r\n]*"
    rb"[\"']([A-Za-z][A-Za-z0-9._-]*)[\"']"
)
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")

# encoding 声明里按「ASCII 兼容、逐字节处理」对待的已知编码（Java 都支持）：根元素名等 ASCII 内容不受影响，
# 非 ASCII 字节通常只出现在注释、属性值里
_SINGLE_BYTE_ENCODINGS = frozenset(
    {
        "us-ascii", "ascii", "latin1", "iso-latin-1", "l1", "cp1252", "cp1251", "cp1250", "koi8-r", "koi8-u", "gbk",
        "gb2312", "gb18030", "big5", "shift_jis", "shift-jis", "sjis", "euc-jp", "euc-kr", "windows-31j", "ms932",
    }
)  # fmt: skip
_MULTI_BYTE_ENCODINGS = frozenset(
    {"gbk", "gb2312", "gb18030", "big5", "shift_jis", "shift-jis", "sjis", "euc-jp", "euc-kr", "windows-31j", "ms932"}
)
_SHIFT_JIS = frozenset({"shift_jis", "shift-jis", "sjis", "windows-31j", "ms932"})
_UCS4_STARTS = (
    b"\x00\x00\x00\x3c",
    b"\x3c\x00\x00\x00",
    b"\x00\x00\x3c\x00",
    b"\x00\x3c\x00\x00",
    b"\x00\x00\xfe\xff",
    b"\xff\xfe\x00\x00",
    b"\x4c\x6f\xa7\x94",
)

_UTF8, _UTF16LE, _UTF16BE, _LATIN1 = range(4)

_XML_NS = "http://www.w3.org/XML/1998/namespace"
_XMLNS_NS = "http://www.w3.org/2000/xmlns/"


class XmlName(NamedTuple):
    ns: str
    local: str


class _XmlFatal(Exception):
    """Xerces 的致命错误：取不到根元素。"""


class _MalformedXml(Exception):
    """字符转换失败（CharConversionException）：Tika 随后把数据截成一半重试。"""


def _replace_per_byte(error: UnicodeError) -> tuple[str, int]:
    """非法 UTF-8 字节逐个替换为 U+FFFD（Go 的 utf8.DecodeRune 对每个非法字节返回一次 RuneError）。"""
    assert isinstance(error, UnicodeDecodeError)
    return "\ufffd", error.start + 1


codecs.register_error("yudao-filetype-replace-per-byte", _replace_per_byte)


def extract_root_element(data: bytes) -> XmlName | None:
    """对应 XmlRootExtractor.extractRootElement(byte[])：字符转换失败时把数据截成一半重试，
    直到没有非法字符或数据耗尽。"""
    while True:
        try:
            return _extract_root_once(data)
        except _MalformedXml:
            new_len = len(data) // 2
            if new_len % 2 == 1:
                new_len -= 1
            if new_len > 0:
                data = data[:new_len]
                continue
            return None
        except _XmlFatal:
            return None


def _decode_multi_byte(body: bytes, enc: str) -> str:
    """近似解码 GBK、Big5、Shift_JIS、EUC 系列：前导字节加合法尾字节得到一个汉字（取 U+4E00，它是合法的名字字符；
    非 Shift_JIS 的 A1-A9 前导字节是符号区，取 U+2022），其余高位字节不合法，得到 U+FFFD。根元素与声明都是 ASCII，
    只有名字里夹杂的高位字节会受影响。"""
    shift_jis = enc in _SHIFT_JIS
    out: list[str] = []
    i = 0
    n = len(body)
    while i < n:
        b = body[i]
        if b < 0x80:
            out.append(chr(b))
            i += 1
            continue
        lead = 0x81 <= b <= 0xFE
        if shift_jis:
            lead = 0x81 <= b <= 0x9F or 0xE0 <= b <= 0xFC
        if lead and i + 1 < n and body[i + 1] >= 0x40 and body[i + 1] not in (0x7F, 0xFF):
            # 前导字节 A1-A9 是符号区（标点、制表符等），不是名字字符
            out.append("\u2022" if not shift_jis and 0xA1 <= b <= 0xA9 else "\u4e00")
            i += 2
            continue
        out.append("\ufffd")
        i += 1
    return "".join(out)


def _is_single_byte_encoding(enc: str) -> bool:
    return enc.startswith(("iso-8859-", "windows-125", "iso8859-")) or enc in _SINGLE_BYTE_ENCODINGS


def _extract_root_once(data: bytes) -> XmlName:
    kind = _UTF8
    body = data
    if data[:4] in _UCS4_STARTS:
        # UCS-4 / EBCDIC 起始字节：不支持
        raise _XmlFatal
    if data[:3] == b"\xef\xbb\xbf":
        body = data[3:]
    elif data[:2] == b"\xfe\xff":
        kind, body = _UTF16BE, data[2:]
    elif data[:2] == b"\xff\xfe":
        kind, body = _UTF16LE, data[2:]
    elif data[:4] == b"\x00\x3c\x00\x3f":
        kind = _UTF16BE
    elif data[:4] == b"\x3c\x00\x3f\x00":
        kind = _UTF16LE

    decl_enc = ""
    if kind == _UTF8:
        m = _DECL_ENCODING_PEEK.match(body[:300])
        if m is not None:
            decl_enc = m.group(1).decode("ascii").lower()
            if _is_single_byte_encoding(decl_enc):
                kind = _LATIN1

    bad_tail = False
    if kind in (_UTF16LE, _UTF16BE):
        if len(body) % 2 == 1:
            # UTF16Reader 读到奇数个字节会抛 CharConversionException（Tika 随后把数据截半重试）
            raise _MalformedXml
        text = body.decode("utf-16-le" if kind == _UTF16LE else "utf-16-be", "surrogatepass")
        lone = _LONE_SURROGATE.search(text)
        if lone is not None:
            # 孤立的代理项：UTF16Reader 抛 CharConversionException，与 UTF-8 的惰性规则一致
            if lone.start() < 5:
                raise _MalformedXml
            text = text[: lone.start()]
            bad_tail = True
    elif kind == _LATIN1:
        text = _decode_multi_byte(body, decl_enc) if decl_enc in _MULTI_BYTE_ENCODINGS else body.decode("latin-1")
    elif decl_enc not in ("", "utf-8"):
        # 声明的编码不是严格的 "UTF-8"（例如 utf8）时 Xerces 用 InputStreamReader，非法字节变成 U+FFFD
        text = body.decode("utf-8", "yudao-filetype-replace-per-byte")
    else:
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError as exc:
            # 解码是惰性的：非法字节之前的内容照常解析，只有解析推进到这里才抛 CharConversionException；
            # 但前 4 个字符是编码探测时一次读完的，非法字节落在其中（含紧跟其后的第 5 个字符位置）会立即失败
            text = body[: exc.start].decode("utf-8")
            if len(text) < 5:
                raise _MalformedXml from None
            bad_tail = True
    return _Scanner(text, kind, bad_tail).parse()


def _is_xml_char(ch: str) -> bool:
    if not ch:
        return False
    r = ord(ch)
    return r in (0x9, 0xA, 0xD) or 0x20 <= r <= 0xD7FF or 0xE000 <= r <= 0xFFFD or 0x10000 <= r <= 0x10FFFF


def _char_flags(ch: str) -> int:
    """XMLChar.CHARS 里 BMP 字符的标志位。"""
    r = ord(ch)
    if r > 0xFFFF:
        return 0
    return xc.RUN_FLAGS[bisect_right(xc.RUN_STARTS, r) - 1]


def _valid_encoding_name(enc: str) -> bool:
    for i, c in enumerate(enc):
        letter = "A" <= c <= "Z" or "a" <= c <= "z"
        if i == 0 and not letter:
            return False
        if not letter and not ("0" <= c <= "9") and c not in "._-":
            return False
    return True


class _Scanner:
    """在解码后的字符序列上解析序言与根元素的起始标签。"""

    def __init__(self, text: str, kind: int, bad_tail: bool) -> None:
        self.r = text
        self.pos = 0
        self.kind = kind
        # 序列之后还有非法字节：读到末尾说明解析器会撞上字符转换错误
        self.bad_tail = bad_tail
        self.has_doctype = False
        # 为真时（DOCTYPE 带 SYSTEM 或 PUBLIC），解析器不会因未声明的实体报致命错误
        self.external_dtd = False
        # 记录内部子集声明的通用实体：True 表示可以出现在属性值里（内部实体且不含 `<`），False 表示外部或含
        # `<`，引用它是致命错误
        self.entities: dict[str, bool] = {}
        # 记录声明过的参数实体的替换文本
        self.pe_values: dict[str, str] = {}
        # 为真时按 XML 1.1 处理：允许 `xmlns:p=""`，不接受以冒号开头的元素名
        self.version11 = False
        # 为真（`standalone="yes"`）时，即使有外部子集，未声明的实体引用也是致命错误
        self.standalone = False

    def _fail(self) -> Exception:
        if self.pos >= len(self.r) and self.bad_tail:
            return _MalformedXml()
        return _XmlFatal()

    def at(self, offset: int) -> str:
        i = self.pos + offset
        return self.r[i] if i < len(self.r) else ""

    def has_prefix(self, prefix: str) -> bool:
        return self.r.startswith(prefix, self.pos)

    def _is_name_start(self, ch: str) -> bool:
        """XML 1.0 下 Xerces 用 XMLChar 的字符表（第 2 版的字母定义），补充平面的字符不算；XML 1.1 下用第 5
        版的区间表。"""
        if not ch:
            return False
        if not self.version11:
            return _char_flags(ch) & xc.MASK_NAME_START != 0
        r = ord(ch)
        return (
            r in (0x3A, 0x5F)
            or 0x41 <= r <= 0x5A
            or 0x61 <= r <= 0x7A
            or 0xC0 <= r <= 0xD6
            or 0xD8 <= r <= 0xF6
            or 0xF8 <= r <= 0x2FF
            or 0x370 <= r <= 0x37D
            or 0x37F <= r <= 0x1FFF
            or 0x200C <= r <= 0x200D
            or 0x2070 <= r <= 0x218F
            or 0x2C00 <= r <= 0x2FEF
            or 0x3001 <= r <= 0xD7FF
            or 0xF900 <= r <= 0xFDCF
            or 0xFDF0 <= r <= 0xFFFD
            or 0x10000 <= r <= 0xEFFFF
        )

    def _is_name_char(self, ch: str) -> bool:
        if not ch:
            return False
        if not self.version11:
            return _char_flags(ch) & xc.MASK_NAME != 0
        r = ord(ch)
        return (
            self._is_name_start(ch)
            or r in (0x2D, 0x2E, 0xB7)
            or 0x30 <= r <= 0x39
            or 0x300 <= r <= 0x36F
            or 0x203F <= r <= 0x2040
        )

    def skip_space(self) -> int:
        start = self.pos
        r, n = self.r, len(self.r)
        while self.pos < n and r[self.pos] in _SPACES:
            self.pos += 1
        return self.pos - start

    def parse_name(self) -> str:
        start = self.pos
        if self.pos >= len(self.r) or not self._is_name_start(self.r[self.pos]):
            return ""
        while self.pos < len(self.r) and self._is_name_char(self.r[self.pos]):
            self.pos += 1
        return self.r[start : self.pos]

    def quoted(self) -> str | None:
        """读取带引号的字面量，返回内容；内容里不能有同种引号。"""
        q = self.at(0)
        if q not in ('"', "'"):
            return None
        self.pos += 1
        start = self.pos
        while self.pos < len(self.r):
            c = self.r[self.pos]
            if c == q:
                value = self.r[start : self.pos]
                self.pos += 1
                return value
            if not _is_xml_char(c):
                return None
            self.pos += 1
        return None

    def quoted_pubid(self) -> bool:
        """读取 PUBLIC 标识符的第一个字面量：只允许 PubidChar（XMLChar 的 MASK_PUBID）。"""
        q = self.at(0)
        if q not in ('"', "'"):
            return False
        self.pos += 1
        while self.pos < len(self.r):
            c = self.r[self.pos]
            if c == q:
                self.pos += 1
                return True
            if _char_flags(c) & xc.MASK_PUBID == 0:
                return False
            self.pos += 1
        return False

    def expect(self, ch: str) -> bool:
        if self.at(0) == ch:
            self.pos += 1
            return True
        return False

    def parse(self) -> XmlName:
        try:
            return self._parse_document()
        except (_XmlFatal, _MalformedXml):
            if self.bad_tail and self.pos >= len(self.r):
                # 解析在非法字节处被迫停下：Tika 把数据截半后重试
                raise _MalformedXml from None
            raise

    def _parse_document(self) -> XmlName:
        if self.has_prefix("<?xml") and self.at(5) in _SPACES:
            self._parse_xml_decl()
        while True:
            self.skip_space()
            if self.pos >= len(self.r):
                raise self._fail()
            if self.has_prefix("<?"):
                self._parse_pi()
            elif self.has_prefix("<!--"):
                self._parse_comment()
            elif self.has_prefix("<!DOCTYPE") and not self.has_doctype:
                self._parse_doctype()
            elif self.at(0) == "<" and self._is_name_start(self.at(1)):
                return self._parse_start_tag()
            else:
                raise self._fail()

    def _parse_xml_decl(self) -> None:
        self.pos += 5
        self.skip_space()
        if not self.has_prefix("version"):
            raise _XmlFatal
        self.pos += 7
        self.skip_space()
        if not self.expect("="):
            raise _XmlFatal
        self.skip_space()
        version = self.quoted()
        if version not in ("1.0", "1.1"):
            raise _XmlFatal
        self.version11 = version == "1.1"
        saw_space = self.skip_space() > 0
        if saw_space and self.has_prefix("encoding"):
            self.pos += 8
            self.skip_space()
            if not self.expect("="):
                raise _XmlFatal
            self.skip_space()
            enc = self.quoted()
            if not enc or not _valid_encoding_name(enc):
                raise _XmlFatal
            self._check_encoding(enc.lower())
            saw_space = self.skip_space() > 0
        if saw_space and self.has_prefix("standalone"):
            self.pos += 10
            self.skip_space()
            if not self.expect("="):
                raise _XmlFatal
            self.skip_space()
            value = self.quoted()
            if value not in ("yes", "no"):
                raise _XmlFatal
            self.standalone = value == "yes"
            self.skip_space()
        if not self.has_prefix("?>"):
            raise _XmlFatal
        self.pos += 2

    def _check_encoding(self, enc: str) -> None:
        """校验 encoding 声明与实际探测到的字节序是否相容。"""
        if self.kind in (_UTF16LE, _UTF16BE):
            if enc in ("utf-16", "utf-16le", "utf-16be", "iso-10646-ucs-2", "ucs-2"):
                return
            raise _XmlFatal
        if self.kind == _LATIN1:
            return
        if enc in ("utf-8", "utf8"):
            return
        raise _XmlFatal

    def _parse_pi(self) -> None:
        self.pos += 2
        target = self.parse_name()
        if target == "" or target.lower() == "xml":
            raise _XmlFatal
        if self.has_prefix("?>"):
            self.pos += 2
            return
        if self.skip_space() == 0:
            raise _XmlFatal
        while self.pos < len(self.r):
            if self.has_prefix("?>"):
                self.pos += 2
                return
            if not _is_xml_char(self.r[self.pos]):
                raise _XmlFatal
            self.pos += 1
        raise self._fail()

    def _parse_comment(self) -> None:
        self.pos += 4
        while self.pos < len(self.r):
            c = self.r[self.pos]
            if c == "-" and self.at(1) == "-":
                if self.at(2) == ">":
                    self.pos += 3
                    return
                raise _XmlFatal
            if not _is_xml_char(c):
                raise _XmlFatal
            self.pos += 1
        raise self._fail()

    def _parse_doctype(self) -> None:
        self.pos += 9
        if self.skip_space() == 0 or self.parse_name() == "":
            raise _XmlFatal
        self.has_doctype = True
        self.skip_space()
        if self.has_prefix("SYSTEM"):
            self.external_dtd = True
            self.pos += 6
            if self.skip_space() == 0 or self.quoted() is None:
                raise _XmlFatal
        elif self.has_prefix("PUBLIC"):
            self.external_dtd = True
            self.pos += 6
            if self.skip_space() == 0 or not self.quoted_pubid() or self.skip_space() == 0 or self.quoted() is None:
                raise _XmlFatal
        self.skip_space()
        if self.at(0) == "[":
            self.pos += 1
            self._skip_internal_subset()
            self.skip_space()
        if not self.expect(">"):
            raise self._fail()

    def _skip_internal_subset(self) -> None:
        """解析 DOCTYPE 的内部子集：只接受空白、参数实体引用、注释、处理指令和四种标记声明，其它内容（例如游离的
        引号）是致命错误；同时记录声明过的通用实体名，供属性值里的 `&name;` 校验。"""
        while self.pos < len(self.r):
            self.skip_space()
            if self.at(0) == "]":
                self.pos += 1
                return
            if self.at(0) == "%":
                self.pos += 1
                name = self.parse_name()
                if name == "" or not self.expect(";"):
                    raise _XmlFatal
                # 参数实体的替换文本必须本身是合法的标记声明（这里只认空串或以 `<` 开头），否则是致命错误
                value = self.pe_values.get(name)
                if value is None or (value.strip() != "" and not value.strip().startswith("<")):
                    raise _XmlFatal
            elif self.has_prefix("<!--"):
                self._parse_comment()
            elif self.has_prefix("<?"):
                self._parse_pi()
            elif self.has_prefix("<!ENTITY"):
                self._parse_entity_decl()
            elif self.has_prefix("<!ELEMENT") or self.has_prefix("<!ATTLIST") or self.has_prefix("<!NOTATION"):
                self.pos += 2
                self._skip_declaration()
            else:
                raise self._fail()
        raise self._fail()

    def _parse_entity_decl(self) -> None:
        """解析 `<!ENTITY ...>`，记录实体名与是否可以出现在属性值里。"""
        self.pos += 8
        if self.skip_space() == 0:
            raise _XmlFatal
        parameter = self.expect("%")
        if parameter and self.skip_space() == 0:
            raise _XmlFatal
        name = self.parse_name()
        if name == "" or self.skip_space() == 0:
            raise _XmlFatal
        value, external = "", True
        if self.at(0) in ('"', "'"):
            literal = self.quoted()
            if literal is None:
                raise _XmlFatal
            value, external = literal, False
        if parameter:
            self.pe_values[name] = value
        elif name not in self.entities:
            self.entities[name] = not external and "<" not in value
        self._skip_declaration()

    def _skip_declaration(self) -> None:
        """跳到标记声明结尾的 `>`，引号里的 `>` 不算。"""
        while self.pos < len(self.r):
            c = self.r[self.pos]
            if c == ">":
                self.pos += 1
                return
            if c in ('"', "'"):
                self.pos += 1
                end = self.r.find(c, self.pos)
                if end == -1:
                    self.pos = len(self.r)
                    raise self._fail()
                self.pos = end + 1
            else:
                if not _is_xml_char(c):
                    raise _XmlFatal
                self.pos += 1
        raise self._fail()

    def _parse_start_tag(self) -> XmlName:
        self.pos += 1  # <
        qname = self.parse_name()
        attrs: list[tuple[str, str, str]] = []
        seen: set[str] = set()
        while True:
            had_space = self.skip_space() > 0
            if self.pos >= len(self.r):
                raise self._fail()
            if self.at(0) == ">":
                self.pos += 1
                break
            if self.at(0) == "/" and self.at(1) == ">":
                self.pos += 2
                break
            if not had_space:
                raise _XmlFatal
            attr_name = self.parse_name()
            if attr_name == "":
                raise _XmlFatal
            self.skip_space()
            if not self.expect("="):
                raise self._fail()
            self.skip_space()
            value = self._attr_value()
            if attr_name in seen:
                raise _XmlFatal
            seen.add(attr_name)
            prefix, local, ok = self._split_qname(attr_name)
            if not ok:
                raise _XmlFatal
            attrs.append((prefix, local, value))

        bindings = {"xml": _XML_NS}
        default_ns = ""
        for prefix, local, value in attrs:
            if prefix == "" and local == "xmlns":
                if value in (_XML_NS, _XMLNS_NS):
                    raise _XmlFatal
                default_ns = value
            elif prefix == "xmlns":
                if (
                    local == "xmlns"
                    or (value == "" and not self.version11)
                    or value == _XMLNS_NS
                    or (local == "xml") != (value == _XML_NS)
                ):
                    raise _XmlFatal
                if value == "":
                    # XML 1.1：取消前缀绑定
                    bindings.pop(local, None)
                else:
                    bindings[local] = value
        # 带前缀的属性必须绑定；展开后同名的属性视为重复
        expanded: set[tuple[str, str]] = set()
        for prefix, local, _ in attrs:
            if prefix == "":
                if local == "xmlns":
                    continue
                key = ("", local)
            elif prefix == "xmlns":
                continue
            else:
                uri = bindings.get(prefix)
                if uri is None:
                    raise _XmlFatal
                key = (uri, local)
            if key in expanded:
                raise _XmlFatal
            expanded.add(key)
        prefix, local, ok = self._split_qname(qname)
        if not ok:
            raise _XmlFatal
        if prefix == "":
            return XmlName(default_ns, local)
        uri = bindings.get(prefix)
        if uri is None:
            raise _XmlFatal
        return XmlName(uri, local)

    def _split_qname(self, qname: str) -> tuple[str, str, bool]:
        """把 `prefix:local` 拆开；多个冒号、空前缀或空本地名都是命名空间错误。"""
        i = qname.find(":")
        if i < 0:
            return "", qname, True
        if i == 0:
            # XML 1.0：Xerces 把以冒号开头的名字整体当作无前缀的本地名；XML 1.1 则报错
            return "", qname, not self.version11
        prefix, local = qname[:i], qname[i + 1 :]
        if prefix == "" or local == "" or ":" in local:
            return "", "", False
        return prefix, local, True

    def _attr_value(self) -> str:
        """读取属性值：不允许 `<`，实体引用认预定义的五个、字符引用和内部子集声明过的实体；DOCTYPE
        带外部子集时放过未声明的实体。"""
        q = self.at(0)
        if q not in ('"', "'"):
            raise self._fail()
        self.pos += 1
        parts: list[str] = []
        while self.pos < len(self.r):
            c = self.r[self.pos]
            if c == q:
                self.pos += 1
                return "".join(parts)
            if c == "<":
                raise _XmlFatal
            if c == "&":
                parts.append(self._reference())
            else:
                if not _is_xml_char(c):
                    raise _XmlFatal
                parts.append(c)
                self.pos += 1
        raise self._fail()

    def _reference(self) -> str:
        self.pos += 1  # &
        if self.at(0) == "#":
            self.pos += 1
            base = 10
            if self.at(0) == "x":
                base = 16
                self.pos += 1
            value = digits = 0
            while self.pos < len(self.r):
                c = self.r[self.pos]
                if "0" <= c <= "9":
                    d = ord(c) - 0x30
                elif base == 16 and "a" <= c <= "f":
                    d = ord(c) - 0x61 + 10
                elif base == 16 and "A" <= c <= "F":
                    d = ord(c) - 0x41 + 10
                else:
                    break
                value = value * base + d
                digits += 1
                self.pos += 1
                if value > 0x10FFFF:
                    raise _XmlFatal
            if digits == 0 or not self.expect(";") or not _is_xml_char(chr(value)):
                raise _XmlFatal
            return chr(value)
        name = self.parse_name()
        if name == "" or not self.expect(";"):
            raise _XmlFatal
        predefined = {"lt": "<", "gt": ">", "amp": "&", "quot": '"', "apos": "'"}
        if name in predefined:
            return predefined[name]
        if name in self.entities:
            if not self.entities[name]:
                raise _XmlFatal
            return ""
        if self.external_dtd and not self.standalone:
            return ""
        raise _XmlFatal
