"""代码生成用到的 hutool 5.8.48 字符串工具（CharSequenceUtil、NamingCase）与 MyBatis Plus NamingStrategy，规则同 Go
参照 `internal/infra/codegen/naming.go`。大小写转换按 Java Character 的单字符映射（映射成多个字符时保持原样）。"""

from __future__ import annotations


def _upper(ch: str) -> str:
    mapped = ch.upper()
    return mapped if len(mapped) == 1 else ch


def _lower(ch: str) -> str:
    mapped = ch.lower()
    return mapped if len(mapped) == 1 else ch


def upper_first(text: str) -> str:
    """hutool upperFirst：首字符转大写。"""
    return _upper(text[0]) + text[1:] if text else ""


def lower_first(text: str) -> str:
    """hutool lowerFirst：首字符转小写。"""
    return _lower(text[0]) + text[1:] if text else ""


def remove_prefix(text: str, prefix: str) -> str:
    """hutool removePrefix：区分大小写地去掉前缀。"""
    return text[len(prefix) :] if prefix and text.startswith(prefix) else text


def _fold(text: str) -> str:
    return "".join(_lower(ch) for ch in text)


def equals_ignore_case(a: str, b: str) -> bool:
    return _fold(a) == _fold(b)


def ends_with_ignore_case(text: str, suffix: str) -> bool:
    return _fold(text).endswith(_fold(suffix))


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
    """hutool toCamelCase(text, '_')：不含 `_` 时原样返回；否则 `_` 之后的字符大写，其余小写，丢弃 `_`。"""
    if "_" not in text:
        return text
    out: list[str] = []
    upper = False
    for ch in text:
        if ch == "_":
            upper = True
        elif upper:
            out.append(_upper(ch))
            upper = False
        else:
            out.append(_lower(ch))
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
        out.append(upper_first(part) if out else lower_first(part))
    return "".join(out)
