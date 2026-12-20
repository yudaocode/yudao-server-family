"""把 tika-mimetypes.xml 里出现的 Java 正则翻译成 Python `re` 的语法，语义保持一致（匹配与否）。

Python 的 `re` 自带反向引用、环视和占有量词，需要翻译的只是默认语义不同的几处：

- `.`：Java 在非 DOTALL 下排除 `\\n \\r \\u0085 \\u2028 \\u2029` 五种行终止符，Python 只排除 `\\n`；
- `\\s`：Java 只认 `[ \\t\\n\\x0B\\f\\r]`，Python 的 `\\s` 还包括 `\\x1c-\\x1f`、`\\x85`、`\\xa0` 等；
- `\\z`：Python 3.12 没有，对应 `\\Z`；
- `\\b`：Java 按 `Character.isLetterOrDigit` 加下划线判定单词字符（Latin-1 范围含带音符的字母，但不含 `²` 等数字符号），
  展开成显式的环视；
- 可变长度的后行断言 `(?<=[\\x00][^\\x00]{0,10})`（x-dbf）：Python 只支持定长，展开成 0 到 10 个定长断言的并集；
- `(?i)` 只对 ASCII 字母生效：编译时统一加 `re.ASCII`（`\\d`、`\\w` 也因此只认 ASCII，与 Java 一致）。

遇到其它没有核对过的构造（`\\p{..}`、类内嵌套、交集等）直接抛 `UnsupportedRegexError`，换新版
tika-mimetypes.xml 时由模型转储测试报警。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_WS = r" \t\n\x0b\f\r"
_DOT = r"[^\n\r\x85\u2028\u2029]"
# Java 的单词字符（Latin-1 范围）：字母、数字、下划线
_WORD = r"0-9A-Za-z_\xaa\xb5\xba\xc0-\xd6\xd8-\xf6\xf8-\xff"
_BOUNDARY = rf"(?:(?<=[{_WORD}])(?![{_WORD}])|(?<![{_WORD}])(?=[{_WORD}]))"
# x-dbf 的 `(?<=[\x00][^\x00]{0,10})`：前面是一个 0 字节，其后跟 0 到 10 个非 0 字节
_VARIABLE_LOOKBEHIND = r"(?<=[\x00][^\x00]{0,10})"
_EXPANDED_LOOKBEHIND = "(?:" + "|".join(rf"(?<=\x00[^\x00]{{{k}}})" for k in range(11)) + ")"
_LEADING_FLAGS = re.compile(r"\(\?[a-z]+\)")
# 只用到这些转义：十六进制、字符类简写、控制字符、锚点、反向引用与标点
_PASS_THROUGH_ESCAPES = frozenset("xudDwWnrtfAB0123456789")


class UnsupportedRegexError(ValueError):
    """Java 正则里出现了本翻译器没有核对过的构造。"""


@dataclass(frozen=True)
class JavaRegex:
    """翻译后的正则。`pattern` 已去掉开头的 `^`（`lookingAt` 在区域起点必然满足）；`inner_anchor` 为真表示
    `^` 还出现在别处，调用方必须按区域切片后再匹配，不能用 pos/endpos。"""

    pattern: re.Pattern[str]
    inner_anchor: bool
    # 是否含对区域末尾敏感的构造（`\b`、`$`、`\Z`、前瞻）：此时不能用整段缓冲区加速搜索
    end_sensitive: bool


def translate_java_regex(pattern: str) -> tuple[str, bool, bool]:
    """返回 (Python 正则文本, 是否有非开头的 `^`, 是否对区域末尾敏感)。"""
    pattern = pattern.replace(_VARIABLE_LOOKBEHIND, _EXPANDED_LOOKBEHIND)
    out: list[str] = []
    flags = _LEADING_FLAGS.match(pattern)
    pos = 0
    dot_all = False
    if flags is not None:
        out.append(flags.group(0))
        dot_all = "s" in flags.group(0)
        pos = flags.end()
    if pattern.startswith("^", pos):
        pos += 1
    inner_anchor = False
    end_sensitive = False
    in_class = False
    n = len(pattern)
    while pos < n:
        c = pattern[pos]
        if c == "\\":
            if pos + 1 >= n:
                raise UnsupportedRegexError(f"正则以反斜杠结尾: {pattern!r}")
            nxt = pattern[pos + 1]
            pos += 2
            if nxt == "s":
                out.append(_WS if in_class else f"[{_WS}]")
            elif nxt == "S":
                if in_class:
                    raise UnsupportedRegexError(f"字符类里的 \\S: {pattern!r}")
                out.append(f"[^{_WS}]")
            elif nxt == "z" and not in_class:
                out.append(r"\Z")
                end_sensitive = True
            elif nxt == "b" and not in_class:
                out.append(_BOUNDARY)
                end_sensitive = True
            elif nxt in _PASS_THROUGH_ESCAPES or (ord(nxt) < 0x80 and not nxt.isalnum()):
                if nxt == "B" or (nxt == "A" and in_class):
                    raise UnsupportedRegexError(f"没有核对过的转义 \\{nxt}: {pattern!r}")
                out.append("\\" + nxt)
            else:
                raise UnsupportedRegexError(f"没有核对过的转义 \\{nxt}: {pattern!r}")
            continue
        pos += 1
        if in_class:
            if c == "]":
                in_class = False
            elif c == "[" or (c == "&" and pattern.startswith("&", pos)):
                raise UnsupportedRegexError(f"字符类里的嵌套或交集: {pattern!r}")
            out.append(c)
            continue
        if c == "[":
            in_class = True
            out.append(c)
            if pattern.startswith("^", pos):
                out.append("^")
                pos += 1
            # `[]...]` 里紧跟开头的 `]` 在 Java 和 Python 里都是字面量，这里不会遇到，遇到时按普通字符处理
        elif c == ".":
            out.append("." if dot_all else _DOT)
        elif c == "^":
            inner_anchor = True
            out.append(c)
        elif c == "$":
            end_sensitive = True
            out.append(c)
        elif c == "(" and pattern.startswith("?", pos):
            if pattern.startswith(("?=", "?!"), pos):
                end_sensitive = True
            elif not pattern.startswith(("?:", "?<=", "?<!", "?>"), pos):
                # 行内标志只允许出现在开头（已在上面处理），其它写法没有核对过
                raise UnsupportedRegexError(f"没有核对过的分组: {pattern!r}")
            out.append(c)
        else:
            out.append(c)
    if in_class:
        raise UnsupportedRegexError(f"字符类没有闭合: {pattern!r}")
    return "".join(out), inner_anchor, end_sensitive


def compile_lookingat(pattern: str) -> JavaRegex:
    """对应 `Matcher.lookingAt`：从区域起点匹配，不要求匹配到末尾。"""
    text, inner_anchor, end_sensitive = translate_java_regex(pattern)
    try:
        compiled = re.compile(text, re.ASCII)
    except re.error as exc:
        raise UnsupportedRegexError(f"无法编译的正则 {pattern!r}: {exc}") from exc
    return JavaRegex(compiled, inner_anchor, end_sensitive)


def compile_matches(pattern: str) -> re.Pattern[str]:
    """对应 `String.matches`（整串匹配），用于 glob 的正则。"""
    text, _, _ = translate_java_regex(pattern)
    try:
        return re.compile(rf"\A(?:{text})\Z", re.ASCII)
    except re.error as exc:
        raise UnsupportedRegexError(f"无法编译的正则 {pattern!r}: {exc}") from exc
