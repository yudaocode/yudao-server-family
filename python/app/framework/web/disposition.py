"""multipart 部件的 Content-Disposition：Tomcat 10.1.55 认定表单部件与 Spring 6.2.19 ContentDisposition 取文件名。

- `form_data_part`：Tomcat FileUploadBase#getFieldName、#getFileName（参数按 ParameterParser 宽松解析），决定部件是
  参数、文件还是跳过；
- `spring_disposition_valid`：Tomcat 接受的部件再由 StandardMultipartHttpServletRequest#parseRequest 交给
  ContentDisposition#parse，抛异常时整个请求按 MultipartException 失败；
- `spring_filename`：MultipartFile#getOriginalFilename()（ContentDisposition#getFilename），为 None 时 Spring 把部件
  当参数。

规则与用例同 Go 参照的 `web.formDataPart`、`springDispositionValid`、`springFilename`（Tomcat 与 Spring 实跑）。
字符集只支持 UTF-8、ISO-8859-1、US-ASCII 及其 JDK 17 别名，其它字符集（如 GBK）保留原值（python/AGENTS.md 第 13 节）。
"""

from __future__ import annotations

import base64
import binascii
import re
import unicodedata

# String#trim 去掉的字符：不大于 U+0020
_JAVA_TRIM = "".join(chr(code) for code in range(0x21))
# Character#isWhitespace 不算空白的空格分隔符：U+00A0、U+2007、U+202F
_NON_BREAKING_SPACES = frozenset((chr(0xA0), chr(0x2007), chr(0x202F)))


def java_trim(text: str) -> str:
    return text.strip(_JAVA_TRIM)


def _java_whitespace(ch: str) -> bool:
    """Character#isWhitespace：空格分隔符（不含 U+00A0、U+2007、U+202F）、行与段分隔符，以及 \\t \\n \\v \\f \\r 和
    U+001C-U+001F。"""
    if ch in "\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f":
        return True
    if ch in _NON_BREAKING_SPACES:
        return False
    return unicodedata.category(ch) in ("Zs", "Zl", "Zp")


def form_data_part(disposition: str) -> tuple[str, str | None, bool] | None:
    """Tomcat 读部件的 Content-Disposition：只有以 `form-data` 开头（不区分大小写的前缀）且 `name` 有值的部件是表单
    部件，否则返回 None（Tomcat 跳过，不计部件数）。返回 (名称, 文件名, 是否文件)：名称按 String#trim；带 `filename`
    参数（包括没有值、空值）时是文件部件，文件名同样 trim，没有值时为空串。"""
    if not disposition.lower().startswith("form-data"):
        return None
    params = _tomcat_params(disposition)
    value = params.get("name")
    if value is None:
        return None
    if "filename" not in params:
        return java_trim(value), None, False
    filename = params["filename"]
    return java_trim(value), java_trim(filename) if filename is not None else "", True


def _tomcat_params(text: str) -> dict[str, str | None]:
    """Tomcat ParameterParser#parse(text, ';')，setLowerCaseNames(true)：

    - 名称到 `=` 或 `;` 为止，值到不在引号内的 `;` 为止（`\\` 转义引号，转义符原样保留）；
    - 名称、值按 Character#isWhitespace 去掉首尾空白，值首尾都是 `"` 时去掉这对引号；空串视为没有值（None）；
    - 名称以 `*` 结尾时按 RFC 2231 解码值并去掉 `*`，否则按 RFC 2047 解码；字符集不支持时保留原值；
    - 名称转小写，同名参数后出现的覆盖先出现的；没有 `=` 的名称值为 None（仍算存在）。
    """
    params: dict[str, str | None] = {}

    def token(start: int, end: int, quoted: bool) -> str | None:
        while start < end and _java_whitespace(text[start]):
            start += 1
        while end > start and _java_whitespace(text[end - 1]):
            end -= 1
        if quoted and end - start >= 2 and text[start] == '"' and text[end - 1] == '"':
            start += 1
            end -= 1
        return text[start:end] if end > start else None

    pos = 0
    length = len(text)
    while pos < length:
        start = pos
        while pos < length and text[pos] not in "=;":
            pos += 1
        name = token(start, pos, False)
        value: str | None = None
        if pos < length and text[pos] == "=":
            pos += 1
            start = pos
            quoted = escaped = False
            while pos < length:
                ch = text[pos]
                if not quoted and ch == ";":
                    break
                if not escaped and ch == '"':
                    quoted = not quoted
                escaped = not escaped and ch == "\\"
                pos += 1
            value = token(start, pos, True)
            if value is not None:
                decoded = (
                    _rfc2231_decode(value) if name is not None and name.endswith("*") else _mime_decode_text(value)
                )
                if decoded is not None:
                    value = decoded
        if pos < length and text[pos] == ";":
            pos += 1
        if name is not None:
            params[name.removesuffix("*").lower()] = value
    return params


def _rfc2231_decode(text: str) -> str | None:
    """RFC2231Utility#decodeText：`字符集'语言'百分号编码`，没有两个 `'` 时原样返回。百分号后的非十六进制字符按 0，
    结尾不完整的 `%` 序列丢弃，其它字符取 UTF-16 码元的低 8 位。字符集不支持时返回 None（调用方保留原值）。"""
    first = text.find("'")
    if first < 0:
        return text
    second = text.find("'", first + 1)
    if second < 0:
        return text
    raw = text[second + 1 :].encode("utf-16-le", "surrogatepass")
    units = [raw[i] | raw[i + 1] << 8 for i in range(0, len(raw), 2)]
    data = bytearray()
    index = 0
    while index < len(units):
        unit = units[index]
        index += 1
        if unit != ord("%"):
            data.append(unit & 0xFF)
            continue
        if index > len(units) - 2:
            break
        data.append(_hex_nibble(units[index]) << 4 | _hex_nibble(units[index + 1]))
        index += 2
    return decode_charset(bytes(data), text[:first])


def _hex_nibble(unit: int) -> int:
    c = chr(unit & 0x7F)
    if "0" <= c <= "9":
        return ord(c) - ord("0")
    if "a" <= c <= "f":
        return ord(c) - ord("a") + 10
    if "A" <= c <= "F":
        return ord(c) - ord("A") + 10
    return 0


class _NotEncodedWord(Exception):
    """不是 RFC 2047 编码字，按普通词处理。"""


class _UnsupportedValue(Exception):
    """编码或字符集不支持，整个值保留原样。"""


_MIME_SPACE = " \t\r\n"


def _mime_decode_text(text: str) -> str | None:
    """Tomcat MimeUtility#decodeText：含 `=?` 时按空白切词，`=?` 开头的词按 RFC 2047 解码；相邻两个编码字之间的空白
    丢弃，其它空白保留。编码字格式不对时当普通词；编码不支持或解码失败时返回 None（调用方保留原值）。"""
    if "=?" not in text:
        return text
    out: list[str] = []
    start_space = end_space = -1
    previous_encoded = False
    offset = 0
    length = len(text)
    while offset < length:
        if text[offset] in _MIME_SPACE:
            start_space = offset
            while offset < length:
                if text[offset] not in _MIME_SPACE:
                    end_space = offset
                    break
                offset += 1
            continue
        word_start = offset
        while offset < length and text[offset] not in _MIME_SPACE:
            offset += 1
        word = text[word_start:offset]
        if word.startswith("=?"):
            try:
                decoded = _decode_encoded_word(word)
            except _UnsupportedValue:
                return None
            except _NotEncodedWord:
                pass
            else:
                if not previous_encoded and start_space != -1:
                    out.append(text[start_space:end_space])
                    start_space = -1
                previous_encoded = True
                out.append(decoded)
                continue
        if start_space != -1:
            out.append(text[start_space:end_space])
            start_space = -1
        previous_encoded = False
        out.append(word)
    return "".join(out)


def _decode_encoded_word(word: str) -> str:
    """MimeUtility#decodeWord：`=?字符集?B 或 Q?编码文本?=`，`?=` 之后的字符忽略。"""
    charset_end = word.find("?", 2)
    if charset_end < 0:
        raise _NotEncodedWord
    encoding_end = word.find("?", charset_end + 1)
    if encoding_end < 0:
        raise _NotEncodedWord
    text_end = word.find("?=", encoding_end + 1)
    if text_end < 0:
        raise _NotEncodedWord
    encoded = word[encoding_end + 1 : text_end]
    if not encoded:
        return ""
    encoding = word[charset_end + 1 : encoding_end]
    if encoding == "B":
        data = _strict_base64(encoded)
    elif encoding == "Q":
        data = _quoted_printable_decode(encoded)
    else:
        raise _UnsupportedValue
    charset = word[2:charset_end].lower()
    if charset in ("us-ascii", "x-us-ascii"):
        # MimeUtility 的 MIME2JAVA 把 us-ascii 映射成 ISO-8859-1
        charset = "iso-8859-1"
    decoded = decode_charset(data, charset)
    if decoded is None:
        raise _UnsupportedValue
    return decoded


def _strict_base64(encoded: str) -> bytes:
    """长度是 4 的倍数时按带填充解码，否则按不带填充解码（不允许出现 `=`）；非法时按不支持处理（Java 抛未捕获的
    IllegalArgumentException，见 python/AGENTS.md 第 13 节）。"""
    if not encoded.isascii() or (len(encoded) % 4 != 0 and "=" in encoded):
        raise _UnsupportedValue
    try:
        return base64.b64decode(encoded + "=" * (-len(encoded) % 4), validate=True)
    except (binascii.Error, ValueError) as error:
        raise _UnsupportedValue from error


def _quoted_printable_decode(text: str) -> bytes:
    """Tomcat QuotedPrintableDecoder：`_` 为空格，`=XX` 为一个字节，`=\\r\\n` 为软换行；非 ASCII 字符先按 US-ASCII 编码
    成 `?`。"""
    data = text.encode("ascii", "replace")
    out = bytearray()
    index = 0
    while index < len(data):
        c = data[index]
        index += 1
        if c == ord("_"):
            out.append(ord(" "))
        elif c == ord("="):
            if index + 1 >= len(data):
                raise _UnsupportedValue
            b1, b2 = data[index], data[index + 1]
            index += 2
            if b1 == ord("\r"):
                if b2 != ord("\n"):
                    raise _UnsupportedValue
                continue
            h1, h2 = _hex_value(b1), _hex_value(b2)
            if h1 < 0 or h2 < 0:
                raise _UnsupportedValue
            out.append(h1 << 4 | h2)
        else:
            out.append(c)
    return bytes(out)


def _hex_value(c: int) -> int:
    if 0x30 <= c <= 0x39:
        return c - 0x30
    if 0x61 <= c <= 0x66:
        return c - 0x61 + 10
    if 0x41 <= c <= 0x46:
        return c - 0x41 + 10
    return -1


# 名称与别名按固定 JDK 17（17.0.17）Charset#aliases() 的全表（Go 参照 output/go/charset-alias/result.log）
_UTF_8 = frozenset({"utf-8", "utf8", "unicode-1-1-utf-8"})
_ISO_8859_1 = frozenset(
    {
        "iso-8859-1",
        "819",
        "8859_1",
        "ibm-819",
        "ibm819",
        "iso8859-1",
        "iso8859_1",
        "iso_8859-1",
        "iso_8859-1:1987",
        "iso_8859_1",
        "cp819",
        "csisolatin1",
        "iso-ir-100",
        "l1",
        "latin1",
    }
)
_US_ASCII = frozenset(
    {
        "us-ascii",
        "646",
        "ansi_x3.4-1968",
        "ansi_x3.4-1986",
        "ascii",
        "ibm367",
        "iso646-us",
        "iso_646.irv:1991",
        "ascii7",
        "cp367",
        "csascii",
        "default",
        "iso-ir-6",
        "iso_646.irv:1983",
        "us",
    }
)


def charset_family(charset: str) -> str | None:
    """字符集名（ASCII 不区分大小写）对应的 UTF-8、ISO-8859-1、US-ASCII 规范名，其它为 None。"""
    if not charset.isascii():
        return None
    name = charset.lower()
    if name in _UTF_8:
        return "UTF-8"
    if name in _ISO_8859_1:
        return "ISO-8859-1"
    if name in _US_ASCII:
        return "US-ASCII"
    return None


def decode_charset(data: bytes, charset: str) -> str | None:
    """`new String(bytes, 字符集名)`：只支持 UTF-8、ISO-8859-1、US-ASCII 及其别名，其它返回 None。UTF-8 的非法序列按
    最大有效前缀替换成一个 U+FFFD（与 Java 解码器相同），US-ASCII 的高位字节换成 U+FFFD。"""
    family = charset_family(charset)
    if family == "UTF-8":
        return data.decode("utf-8", "replace")
    if family == "ISO-8859-1":
        return data.decode("latin-1")
    if family == "US-ASCII":
        return data.decode("ascii", "replace")
    return None


# Spring ContentDisposition 识别 RFC 2047 编码字（Java 的 `[0-9a-zA-Z-_]` 写成 `[0-9a-zA-Z_-]`）
_SPRING_BASE64_WORD = re.compile(r"=\?([0-9a-zA-Z_-]+)\?B\?([+/0-9a-zA-Z]+=*)\?=")
_SPRING_QP_WORD = re.compile(r"=\?([0-9a-zA-Z_-]+)\?Q\?([!->@-~]+)\?=")
_RFC5987_ATTR_CHAR = frozenset("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ!#$&+-.^_`|~")


def spring_disposition_valid(header: str) -> bool:
    """部件的 Content-Disposition 能否被 Spring 6.2.19 ContentDisposition#parse 解析（只判断会抛异常的情形）：

    - 按不在引号内的 `;` 切分（`\\` 转义引号），各段 String#trim 后跳过空段；类型之后的每一段必须含 `=`；
    - 值以 `"` 开头且整段以 `"` 结尾时必须至少还有一个字符（`x="` 截取越界）；
    - `size` 必须是 Long#parseLong 能解析的整数；
    - `filename*` 带 `字符集'语言'` 时字符集只能是 UTF-8 或 ISO-8859-1，值里只能有 RFC 5987 attr-char 和合法的 `%XX`；
    - 先于 `filename*` 出现的 `filename` 以 `=?` 开头时按编码字检查：Base64 按 java.util.Base64 的填充规则，
      quoted-printable 的 `=` 之后必须是两个十六进制字符；字符集名首字符须是字母或数字。

    编码字里 JDK 不支持的字符集名 Java 同样报错，这里无法逐个判定，按支持处理（python/AGENTS.md 第 13 节）。
    """
    filename_set = False
    for part in _spring_tokenize(header)[1:]:
        eq = part.find("=")
        if eq < 0:
            return False
        attribute = _spring_attribute(part[:eq])
        value = part[eq + 1 :]
        if value.startswith('"') and part.endswith('"'):
            if eq + 2 > len(part) - 1:
                return False
            value = part[eq + 2 : len(part) - 1]
        if attribute == "filename*":
            if not _rfc5987_valid(value):
                return False
            filename_set = True
        elif attribute == "filename" and not filename_set:
            if value.startswith("=?") and not _encoded_words_valid(value):
                return False
            filename_set = True
        elif attribute == "size" and not _java_parse_long(value):
            return False
    return True


def _spring_tokenize(header: str) -> list[str]:
    """ContentDisposition#tokenize：第一段是类型，其余按不在引号内的 `;` 切分并 trim，空段跳过。"""
    index = header.find(";")
    if index < 0:
        return [java_trim(header)]
    parts = [java_trim(header[:index])]
    length = len(header)
    while index < length:
        following = index + 1
        quoted = escaped = False
        while following < length:
            ch = header[following]
            if ch == ";" and not quoted:
                break
            if not escaped and ch == '"':
                quoted = not quoted
            escaped = not escaped and ch == "\\"
            following += 1
        part = java_trim(header[index + 1 : following])
        if part:
            parts.append(part)
        index = following
    return parts


def _spring_attribute(name: str) -> str:
    """属性名按 toLowerCase(Locale.ROOT) 转小写，只用来与 `filename`、`filename*`、`size` 比较：含非 ASCII 字符的
    名称在 Java 里转小写后不会等于它们，所以只转换 ASCII 字母。"""
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in name)


def _java_parse_long(text: str) -> bool:
    """Long#parseLong：可选的 `+`、`-` 后接至少一个十进制数字，在 long 范围内（数字按 Character#digit，包括非 ASCII
    数字）。"""
    digits = text[1:] if text[:1] in ("+", "-") else text
    if not digits or not all(unicodedata.decimal(c, -1) >= 0 for c in digits):
        return False
    value = int("".join(str(unicodedata.decimal(c)) for c in digits))
    if text.startswith("-"):
        value = -value
    return -(1 << 63) <= value < (1 << 63)


def _java_parse_hex(text: str) -> int | None:
    """Integer#parseInt(text, 16)：可选的 `+`、`-` 后接至少一个十六进制数字（这里只会是 ASCII 字符）。"""
    digits = text[1:] if text[:1] in ("+", "-") else text
    if not digits or any(c not in "0123456789abcdefABCDEF" for c in digits):
        return None
    value = int(digits, 16)
    return -value if text.startswith("-") else value


def _rfc5987_split(value: str) -> tuple[str | None, str]:
    """`字符集'语言'编码文本`：返回 (字符集族, 编码文本)；没有两个 `'` 时字符集按 US-ASCII。字符集不是 UTF-8、
    ISO-8859-1 时字符集族为 None。"""
    first = value.find("'")
    if first >= 0:
        second = value.find("'", first + 1)
        if second >= 0:
            family = charset_family(java_trim(value[:first]))
            return (family if family in ("UTF-8", "ISO-8859-1") else None), value[second + 1 :]
    return "US-ASCII", value


def _rfc5987_valid(value: str) -> bool:
    """`filename*` 的值能否解码（ContentDisposition#decodeRfc5987Filename 按字符集取字节后逐字节检查；非 ASCII 字符
    取字节后都不是 attr-char，同样报错）。"""
    family, encoded = _rfc5987_split(value)
    if family is None:
        return False
    index = 0
    length = len(encoded)
    while index < length:
        c = encoded[index]
        if c in _RFC5987_ATTR_CHAR:
            index += 1
        elif c == "%" and index < length - 2:
            if _java_parse_hex(encoded[index + 1 : index + 3]) is None:
                return False
            index += 3
        else:
            return False
    return True


def _encoded_words_valid(value: str) -> bool:
    """以 `=?` 开头的 filename：先找 Base64 编码字，没有再找 quoted-printable 编码字，都没有时原样取值。"""
    words = _SPRING_BASE64_WORD.findall(value)
    if words:
        return all(_java_charset_name(charset) and _java_base64_valid(text) for charset, text in words)
    for charset, text in _SPRING_QP_WORD.findall(value):
        if not _java_charset_name(charset):
            return False
        index = 0
        while index < len(text):
            if text[index] == "=" and index < len(text) - 2:
                if _hex_value(ord(text[index + 1])) < 0 or _hex_value(ord(text[index + 2])) < 0:
                    return False
                index += 2
            index += 1
    return True


def _java_charset_name(name: str) -> bool:
    """Charset#checkName：首字符必须是字母或数字（编码字的正则已限定其余字符）。"""
    return name[0].isascii() and name[0].isalnum()


def _java_base64_valid(text: str) -> bool:
    """java.util.Base64 基本解码器能否解码：没有填充时最后一组不能只有 1 个字符；有填充时只能是 2 个字符加 `==` 或
    3 个字符加 `=`。"""
    data = text.rstrip("=")
    pads = len(text) - len(data)
    remainder = len(data) % 4
    if remainder == 0:
        return pads == 0
    if remainder == 1:
        return False
    if remainder == 2:
        return pads in (0, 2)
    return pads in (0, 1)


def spring_filename(header: str) -> str | None:
    """Spring 6.2.19 ContentDisposition#parse(header).getFilename()（调用方已按 spring_disposition_valid 确认能解析）：

    - 属性名只认 `filename*` 与 `filename`；值以 `"` 开头且整段以 `"` 结尾时去掉这对引号，否则从 `=` 之后原样取，
      值不 trim；
    - `filename*` 总是覆盖之前的文件名（RFC 5987 解码）；`filename` 只在还没有文件名时取：以 `=?` 开头时按编码字解码，
      否则含 `\\` 时按引号对解码，再否则原样；
    - 都没有时返回 None。
    """
    filename: str | None = None
    for part in _spring_tokenize(header)[1:]:
        eq = part.find("=")
        if eq < 0:
            continue
        attribute = _spring_attribute(part[:eq])
        value = part[eq + 1 :]
        if value.startswith('"') and part.endswith('"') and eq + 2 <= len(part) - 1:
            value = part[eq + 2 : len(part) - 1]
        if attribute == "filename*":
            filename = _spring_rfc5987(value)
        elif attribute == "filename" and filename is None:
            if value.startswith("=?"):
                filename = _spring_encoded_words(value)
            elif "\\" in value:
                filename = _spring_quoted_pairs(value)
            else:
                filename = value
    return filename


def _spring_rfc5987(value: str) -> str:
    """ContentDisposition#decodeRfc5987Filename：attr-char 原样，`%XX` 按 Integer#parseInt(16) 取低 8 位（`%-1` 得到
    0xFF），最后按字符集解码。"""
    family, encoded = _rfc5987_split(value)
    data = bytearray()
    index = 0
    while index < len(encoded):
        if encoded[index] == "%" and index < len(encoded) - 2:
            number = _java_parse_hex(encoded[index + 1 : index + 3])
            data.append((number or 0) & 0xFF)
            index += 3
            continue
        data.append(ord(encoded[index]) & 0xFF)
        index += 1
    return decode_charset(bytes(data), family or "US-ASCII") or ""


def _spring_encoded_words(value: str) -> str:
    """以 `=?` 开头的 filename：Base64 编码字全部解码后拼接；没有时 quoted-printable 编码字（`_` 为空格，`=XX` 为一个
    字节，末尾不足两个字符的 `=` 原样）全部解码后拼接；都没有时原值。任一编码字的字符集不支持时返回原值。"""
    out: list[str] = []
    words = _SPRING_BASE64_WORD.findall(value)
    if words:
        for charset, text in words:
            data = text.rstrip("=")
            try:
                raw = base64.b64decode(data + "=" * (-len(data) % 4), validate=True)
            except (binascii.Error, ValueError):
                return value
            decoded = decode_charset(raw, charset)
            if decoded is None:
                return value
            out.append(decoded)
        return "".join(out)
    qp_words = _SPRING_QP_WORD.findall(value)
    if not qp_words:
        return value
    for charset, text in qp_words:
        data_qp = bytearray()
        index = 0
        while index < len(text):
            if text[index] == "_":
                data_qp.append(ord(" "))
                index += 1
            elif text[index] == "=" and index < len(text) - 2:
                data_qp.append(_hex_value(ord(text[index + 1])) << 4 | _hex_value(ord(text[index + 2])))
                index += 3
            else:
                data_qp.append(ord(text[index]))
                index += 1
        decoded = decode_charset(bytes(data_qp), charset)
        if decoded is None:
            return value
        out.append(decoded)
    return "".join(out)


def _spring_quoted_pairs(value: str) -> str:
    """ContentDisposition#decodeQuotedPairs：`\\"`、`\\\\` 去掉反斜杠，`\\` 加其它字符原样，末尾的 `\\` 保留。"""
    out: list[str] = []
    index = 0
    while index < len(value):
        if value[index] == "\\" and index + 1 < len(value):
            index += 1
            if value[index] not in ('"', "\\"):
                out.append("\\")
        out.append(value[index])
        index += 1
    return "".join(out)
