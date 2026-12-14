"""代码生成用到的 hutool 5.8.48 字符串工具（CharSequenceUtil、NamingCase）与 MyBatis Plus NamingStrategy，规则同 Go
参照 `internal/infra/codegen/naming.go`。大小写转换按 Java 17 Character 的单码点映射（UnicodeData 简单映射）。"""

from __future__ import annotations

# Python 3.12（Unicode 15）str.upper/lower 取单字符结果与 Java 17 Character.toUpperCase/toLowerCase（Unicode 13）不同的
# 码位，由 Java 17 对全部码位实测导出后逐一核对：带下标 iota 的希腊字母大写为标题形式（Python 完整映射是两个字符）、
# U+0130 小写为 i（Python 为 i 加组合点）、Unicode 14/15 新增的字母 Java 17 不转换
_UPPER_EXTRA = {0x1FB3: 0x1FBC, 0x1FC3: 0x1FCC, 0x1FF3: 0x1FFC} | {
    cp: cp + 8 for base in (0x1F80, 0x1F90, 0x1FA0) for cp in range(base, base + 8)
}
_LOWER_EXTRA = {0x130: 0x69}
_UNMAPPED_IN_JAVA17 = frozenset(
    (0x2C2F, 0x2C5F, 0xA7C0, 0xA7C1, 0xA7D0, 0xA7D1, *range(0xA7D6, 0xA7DA), *range(0x10570, 0x105BD))
)


def _upper(ch: str) -> str:
    """Character.toUpperCase(int)。"""
    cp = ord(ch)
    if cp < 0x80:
        return ch.upper()
    if cp in _UNMAPPED_IN_JAVA17:
        return ch
    if cp in _UPPER_EXTRA:
        return chr(_UPPER_EXTRA[cp])
    mapped = ch.upper()
    return mapped if len(mapped) == 1 else ch


def _lower(ch: str) -> str:
    """Character.toLowerCase(int)。"""
    cp = ord(ch)
    if cp < 0x80:
        return ch.lower()
    if cp in _UNMAPPED_IN_JAVA17:
        return ch
    if cp in _LOWER_EXTRA:
        return chr(_LOWER_EXTRA[cp])
    mapped = ch.lower()
    return mapped if len(mapped) == 1 else ch


def _char_equals_ignore_case(a: str, b: str) -> bool:
    """String#regionMatches(true, ...) 对一对字符的判断：相同，或转大写后相同，或大写再转小写后相同。"""
    if a == b:
        return True
    upper_a, upper_b = _upper(a), _upper(b)
    return upper_a == upper_b or _lower(upper_a) == _lower(upper_b)


def _utf16_length(text: str) -> int:
    return len(text) if text.isascii() else len(text) + sum(1 for ch in text if ord(ch) > 0xFFFF)


def _upper_char(ch: str) -> str:
    """Character.toUpperCase(char)：补充平面字符在 Java 里是两个代理项，逐个 char 转换时都不变。"""
    return ch if ord(ch) > 0xFFFF else _upper(ch)


def _lower_char(ch: str) -> str:
    """Character.toLowerCase(char)，补充平面字符同上不变。"""
    return ch if ord(ch) > 0xFFFF else _lower(ch)


def upper_first(text: str) -> str:
    """hutool 5.8.48 upperFirst：取首个 UTF-16 码元，`Character.isLowerCase(char)` 时转大写，否则原样（标题字母 ǅ
    不变；补充平面首字符的 charAt(0) 是高代理项，原样保留）。Python `str.islower` 与 Java 17 对全部 BMP 码元的判断
    一致，见 `tests/infra/codegen/fixtures/hutool-first-case.tsv`。"""
    if not text or ord(text[0]) > 0xFFFF or not text[0].islower():
        return text
    return _upper(text[0]) + text[1:]


def lower_first(text: str) -> str:
    """hutool 5.8.48 lowerFirst：首个 UTF-16 码元 `Character.isUpperCase(char)` 时转小写，否则原样（同上）。"""
    if not text or ord(text[0]) > 0xFFFF or not text[0].isupper():
        return text
    return _lower(text[0]) + text[1:]


def remove_prefix(text: str, prefix: str) -> str:
    """hutool removePrefix：区分大小写地去掉前缀。"""
    return text[len(prefix) :] if prefix and text.startswith(prefix) else text


def equals_ignore_case(a: str, b: str) -> bool:
    """String#equalsIgnoreCase（JDK 17）：UTF-16 长度相同且逐字符（补充平面字符按码点）忽略大小写相等。码点个数不同而
    UTF-16 长度相同时必有代理项与普通字符相对，Java 也判为不等。"""
    if len(a) != len(b) or _utf16_length(a) != _utf16_length(b):
        return False
    return all(_char_equals_ignore_case(x, y) for x, y in zip(a, b, strict=True))


def ends_with_ignore_case(text: str, suffix: str) -> bool:
    """hutool endWithIgnoreCase → String#regionMatches(true, 末尾对齐, suffix, 0, suffix.length())。"""
    if len(suffix) > len(text):
        return False
    return equals_ignore_case(text[len(text) - len(suffix) :], suffix)


def remove_suffix_ignore_case(text: str, suffix: str) -> str:
    if suffix and ends_with_ignore_case(text, suffix):
        return text[: len(text) - len(suffix)]
    return text


def sub_before(text: str, separator: str) -> str:
    """hutool subBefore(text, sep, false)：第一个分隔符之前；没有分隔符时为原串。"""
    return text.partition(separator)[0]


def sub_after(text: str, separator: str) -> str:
    """hutool subAfter(text, sep, false)：第一个分隔符之后；没有分隔符时为空串。"""
    return text.partition(separator)[2]


def to_camel_case(text: str) -> str:
    """hutool toCamelCase(text, '_')：不含 `_` 时原样返回；否则 `_` 之后的字符大写，其余小写，丢弃 `_`。按 UTF-16 码元
    逐个转换（`Character.toUpperCase(char)`），补充平面字符原样保留。"""
    if "_" not in text:
        return text
    out: list[str] = []
    upper = False
    for ch in text:
        if ch == "_":
            upper = True
        elif upper:
            out.append(_upper_char(ch))
            upper = False
        else:
            out.append(_lower_char(ch))
    return "".join(out)


def to_symbol_case(text: str, symbol: str) -> str:
    """hutool NamingCase#toSymbolCase：驼峰转分隔符形式，连续大写按专有名词保留（`ABCDef` → `ABC_def`）。"""
    out: list[str] = []
    for i, ch in enumerate(text):
        if ch.isupper():
            has_next = i + 1 < len(text)
            nxt = text[i + 1] if has_next else ""
            next_lower_or_none = not has_next or nxt.islower()
            if i == 0 or text[i - 1] == symbol:
                if next_lower_or_none:
                    ch = _lower(ch)
            elif text[i - 1].islower():
                out.append(symbol)
                if next_lower_or_none or (has_next and "0" <= nxt <= "9"):
                    ch = _lower(ch)
            elif has_next and nxt.islower():
                out.append(symbol)
                ch = _lower(ch)
        out.append(ch)
    return "".join(out)


def to_underline_case(text: str) -> str:
    return to_symbol_case(text, "_")


def sanitize_comment(comment: str) -> str:
    """CodegenBuilder#sanitizeComment：英文双引号、单引号换成中文引号。"""
    return comment.replace('"', "“").replace("'", "‘")


def count_of(text: str, needle: str) -> int:
    """hutool StrUtil.count：不重叠的出现次数。"""
    return text.count(needle) if needle else 0


def remove_line_contains(content: str, sequence: str) -> str:
    """yudao StrUtils.removeLineContains：按 `\\n` 切分（Java split 丢弃末尾空串），去掉包含指定内容的行。"""
    if not content or not sequence:
        return content
    lines = content.split("\n")
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(line for line in lines if sequence not in line)


def underline_to_camel(name: str) -> str:
    """MyBatis Plus NamingStrategy#underlineToCamel：全大写（含数字、`_`、`/`）或同时含大写与 `_`/`/` 时先整体转
    小写，再按 `_` 切分、去掉空段，第一段首字母小写、其余段首字母大写。"""
    if not name.strip():
        return ""
    capital_mode, has_upper, has_separator = True, False, False
    for ch in name:
        upper = "A" <= ch <= "Z"
        separator = ch in "_/"
        has_upper = has_upper or upper
        has_separator = has_separator or separator
        if not (upper or separator or "0" <= ch <= "9"):
            capital_mode = False
    if capital_mode or (has_upper and has_separator):
        name = name.lower()
    out: list[str] = []
    for part in name.split("_"):
        if not part.strip():
            continue
        # 首字符按单码点映射转换（与本次修订前相同；MyBatis-Plus 用 String 的整体映射，补充平面与标题字母的差异未对齐）
        out.append((_upper(part[0]) if out else _lower(part[0])) + part[1:])
    return "".join(out)
