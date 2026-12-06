"""异常的安全投影：应用日志（`logging.JsonFormatter` 的 error 字段）与 API 错误日志（`apilog.exception`）共用。

Java 把异常消息、根因与栈原样写进错误日志和应用日志；异常文本可能带上请求数据、驱动回显的值或连接串里的凭据
（python/AGENTS.md 第 13 节记为有意差异）。这里保留异常类型、受控摘要与栈位置（模块、函数、文件、行号），不带
局部变量与源码行：

- 摘要：`str(异常)` 取不到时为 `<unprintable>`；只看前 4096 个字符；控制字符与连续空白合成一个空格；屏蔽 URL
  里的用户名密码、`Bearer`/`Basic`/`Digest` 等凭据、敏感键（pass、token、secret、cookie、session、api key 等）后的
  值（Authorization、Cookie 屏蔽到末尾）、JWT、邮箱地址、手机号与单引号里的字面量（驱动回显的数据值，如
  `Duplicate entry '…'`；key、column、table、database 后面的标识符保留）；最多 300 个字符。
- 这是尽力而为的启发式：没有引号、带空格的值只屏蔽第一个词，双引号里的数据值不屏蔽（python/AGENTS.md 第 13 节）。
- 原因链：`__cause__`，没有时取未被抑制的 `__context__`，最多 16 层，防环。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePath
from types import TracebackType

SUMMARY_MAX_LENGTH = 300
# 只投影异常文本的前这么多字符：屏蔽之后最多留 300 个字符，再长的部分不会出现在结果里
RAW_MAX_LENGTH = 4096
MAX_CHAIN = 16
MASK = "***"

# 都是线性时间的写法：词首用反向断言限定、量词用占有式，不在长串里逐位回溯
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]+")
_SPACES = re.compile(r"\s{2,}")
# userinfo 到最后一个 @（密码里可以有裸 @）
_URL_USERINFO = re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]*+://)(?:[^/\s@]++@)++")
_AUTH_SCHEME = re.compile(r"(?i)\b(bearer|basic|digest|negotiate|ntlm)\s++[A-Za-z0-9._~+/=-]++")
# 键与分隔符（键可带引号，如 JSON 的 "token": ）；值另行匹配，引号里允许反斜杠转义
_KEY_SEPARATOR = re.compile(r"""(?<![\w-])([\w-]++)(["']?\s*+[:=]\s*+)""")
_VALUE = re.compile(r""""(?:[^"\\]++|\\.)*+"|'(?:[^'\\]++|\\.)*+'|[^\s,;&)}\]]++""")
_SENSITIVE_KEY = re.compile(
    r"(?i)pass|pwd|secret|token|credential|authorization|cookie|session|api[_-]?key|private[_-]?key|access[_-]?key"
)
# 值里有空格或分号的请求头（Authorization: Digest a=b, c=d；Cookie: a=b; c=d），屏蔽到末尾
_WHOLE_VALUE_KEY = re.compile(r"(?i)authorization|cookie")
_JWT = re.compile(r"(?<![\w-])eyJ[\w-]++\.[\w-]++(?:\.[\w-]++)?")
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]++@[A-Za-z0-9-]++(?:\.[A-Za-z0-9-]++)++")
_MOBILE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
# MySQL 文案里 key、column、table、database 后面的单引号是标识符，连同关键字整体匹配、原样保留以便定位
_SINGLE_QUOTED = re.compile(r"(?i)(\b(?:key|column|table|database) )?'[^']*+'")


@dataclass(frozen=True, slots=True)
class Frame:
    module: str
    qualname: str
    file_name: str
    line: int


def full_name(error: BaseException) -> str:
    cls = type(error)
    return f"{cls.__module__}.{cls.__qualname__}"


def _raw_text(error: BaseException) -> str:
    try:
        return str(error)
    except Exception:
        return "<unprintable>"


def _mask_sensitive_pairs(text: str) -> str:
    """敏感键（键名含 password、token 等）后的值换成掩码。逐个键检查，非敏感键的值里嵌着的敏感键（`a=token=x`）
    同样屏蔽。"""
    parts: list[str] = []
    position = 0
    for match in _KEY_SEPARATOR.finditer(text):
        if match.start() < position or _SENSITIVE_KEY.search(match.group(1)) is None:
            continue
        if _WHOLE_VALUE_KEY.search(match.group(1)) is not None:
            parts.append(text[position : match.end()])
            parts.append(MASK)
            position = len(text)
            break
        value = _VALUE.match(text, match.end())
        if value is None:
            continue
        parts.append(text[position : match.end()])
        parts.append(MASK)
        position = value.end()
    parts.append(text[position:])
    return "".join(parts)


def _mask_quoted(match: re.Match[str]) -> str:
    return match.group(0) if match.group(1) else "'" + MASK + "'"


def safe_summary(error: BaseException) -> str:
    """受控摘要（见模块说明）。"""
    text = _CONTROL.sub(" ", _raw_text(error)[:RAW_MAX_LENGTH])
    text = _URL_USERINFO.sub(r"\1" + MASK + "@", text)
    text = _AUTH_SCHEME.sub(r"\1 " + MASK, text)
    text = _mask_sensitive_pairs(text)
    text = _JWT.sub(MASK, text)
    text = _EMAIL.sub(MASK, text)
    text = _MOBILE.sub(MASK, text)
    text = _SINGLE_QUOTED.sub(_mask_quoted, text)
    text = _SPACES.sub(" ", text).strip()
    if len(text) > SUMMARY_MAX_LENGTH:
        text = text[:SUMMARY_MAX_LENGTH] + "…"
    return text


def safe_message(error: BaseException) -> str:
    """`类名: 摘要`（hutool ExceptionUtil#getMessage 的格式）。"""
    return f"{type(error).__name__}: {safe_summary(error)}"


def cause_chain(error: BaseException) -> list[BaseException]:
    """从外到内的原因链，第一个是 error 本身。"""
    chain = [error]
    seen = {id(error)}
    current = error
    while len(chain) < MAX_CHAIN:
        cause = current.__cause__
        if cause is None and not current.__suppress_context__:
            cause = current.__context__
        if cause is None or id(cause) in seen:
            break
        seen.add(id(cause))
        chain.append(cause)
        current = cause
    return chain


def frames(tb: TracebackType | None) -> list[Frame]:
    """栈位置，最内层（抛出处）在前，与 Java 栈的顺序相同。"""
    result: list[Frame] = []
    while tb is not None:
        code = tb.tb_frame.f_code
        module = str(tb.tb_frame.f_globals.get("__name__", ""))
        result.append(Frame(module, code.co_qualname, PurePath(code.co_filename).name, tb.tb_lineno or 0))
        tb = tb.tb_next
    result.reverse()
    return result


def safe_stack_trace(error: BaseException) -> str:
    """`全名: 摘要` 加 `\\tat 模块.函数(文件:行)`，原因链按 Java 的 `Caused by: ` 依次接在后面。"""
    lines: list[str] = []
    for index, item in enumerate(cause_chain(error)):
        prefix = "" if index == 0 else "Caused by: "
        lines.append(f"{prefix}{full_name(item)}: {safe_summary(item)}")
        lines.extend(f"\tat {f.module}.{f.qualname}({f.file_name}:{f.line})" for f in frames(item.__traceback__))
    return "\n".join(lines)
