"""请求 VO 的校验：约束与 Java 注解的文案写在 schema 字段上（`Annotated[..., NotEmpty("...")]`）。

按字段声明顺序校验，每个字段在第一个不满足的约束处停下；全部字段之后再按声明顺序执行 `@assert_true` 方法
（对应 Java `@AssertTrue`）。返回第一个违规的文案，由调用方包装成「请求参数不正确:文案」。
Java 不保证多个违规时取哪一条，这一取法记在 python/AGENTS.md「与 Java 的差异」。
"""

from __future__ import annotations

import ipaddress
import re
import stringprep
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel
from pydantic.alias_generators import to_camel

from app.framework.common.exception import invalid_param
from app.framework.common.util.text import trim_control, utf16_length
from app.framework.web.body import parse_decimal_int


class Rule:
    """字段约束。check 返回违规文案，满足时返回 None。"""

    def check(self, value: Any) -> str | None:
        raise NotImplementedError


@dataclass(frozen=True)
class NotNull(Rule):
    message: str

    def check(self, value: Any) -> str | None:
        return self.message if value is None else None


@dataclass(frozen=True)
class NotEmpty(Rule):
    """@NotEmpty：null 或长度为 0。"""

    message: str

    def check(self, value: Any) -> str | None:
        return self.message if value is None or len(value) == 0 else None


@dataclass(frozen=True)
class NotBlank(Rule):
    """@NotBlank：null，或 String#trim 后为空。"""

    message: str

    def check(self, value: Any) -> str | None:
        return self.message if value is None or not trim_control(value) else None


@dataclass(frozen=True)
class Size(Rule):
    """@Size(max)：null 视为合法，按 UTF-16 码元计数（与 Hibernate @Length 同样按 String#length）。"""

    max: int
    message: str
    min: int = 0

    def check(self, value: Any) -> str | None:
        if value is None:
            return None
        return None if self.min <= utf16_length(value) <= self.max else self.message


_EMAIL_ATOM = "a-z0-9!#$%&'*+/=?^_`{|}~\u0080-\uffff-"
_EMAIL_QUOTED = "(?:[a-z0-9!#$%&'*.(),<>\\[\\]:;  @+/=?^_`{|}~\u0080-\uffff-]|\\\\\\\\|\\\\\")"
_EMAIL_LOCAL = re.compile(
    f'(?:[{_EMAIL_ATOM}]+|"{_EMAIL_QUOTED}+")(?:\\.(?:[{_EMAIL_ATOM}]+|"{_EMAIL_QUOTED}+"))*',
    re.IGNORECASE,
)
# DomainNameUtil（Hibernate Validator 8.0.3）：DOMAIN_LABEL 后接的 `+` 在 Java 里构成占有量词 `X++`，原样保留
_EMAIL_DOMAIN_CHARS = "[a-z\u0080-\uffff0-9!#$%&'*+/=?^_`{|}~]"
_EMAIL_DOMAIN_LABEL = f"(?:{_EMAIL_DOMAIN_CHARS}-*)*{_EMAIL_DOMAIN_CHARS}+"
_EMAIL_HOST = f"{_EMAIL_DOMAIN_LABEL}+(?:\\.{_EMAIL_DOMAIN_LABEL}+)*"
_EMAIL_IP_DOMAIN = "[0-9]{1,3}\\.[0-9]{1,3}\\.[0-9]{1,3}\\.[0-9]{1,3}"
_EMAIL_IP_V6_DOMAIN = (
    "(?:(?:[0-9a-fA-F]{1,4}:){7,7}[0-9a-fA-F]{1,4}|(?:[0-9a-fA-F]{1,4}:){1,7}:|(?:[0-9a-fA-F]{1,4}:){1,6}:"
    "[0-9a-fA-F]{1,4}|(?:[0-9a-fA-F]{1,4}:){1,5}(?::[0-9a-fA-F]{1,4}){1,2}|(?:[0-9a-fA-F]{1,4}:){1,4}"
    "(?::[0-9a-fA-F]{1,4}){1,3}|(?:[0-9a-fA-F]{1,4}:){1,3}(?::[0-9a-fA-F]{1,4}){1,4}|(?:[0-9a-fA-F]{1,4}:){1,2}"
    "(?::[0-9a-fA-F]{1,4}){1,5}|[0-9a-fA-F]{1,4}:(?:(?::[0-9a-fA-F]{1,4}){1,6})|:(?:(?::[0-9a-fA-F]{1,4}){1,7}|:)"
    "|fe80:(?::[0-9a-fA-F]{0,4}){0,4}%[0-9a-zA-Z]{1,}|::(?:ffff(:0{1,4}){0,1}:){0,1}(?:(?:25[0-5]|(?:2[0-4]"
    "|1{0,1}[0-9]){0,1}[0-9])\\.){3,3}(?:25[0-5]|(?:2[0-4]|1{0,1}[0-9]){0,1}[0-9])|(?:[0-9a-fA-F]{1,4}:){1,4}:"
    "(?:(?:25[0-5]|(?:2[0-4]|1{0,1}[0-9]){0,1}[0-9])\\.){3,3}(?:25[0-5]|(?:2[0-4]|1{0,1}[0-9]){0,1}[0-9]))"
)
# Java CASE_INSENSITIVE 不带 UNICODE_CASE，只折叠 ASCII 字母（`ı` 不等于 `I`）
_EMAIL_DOMAIN = re.compile(
    f"{_EMAIL_HOST}|\\[{_EMAIL_IP_DOMAIN}\\]|\\[IPv6:{_EMAIL_IP_V6_DOMAIN}\\]", re.IGNORECASE | re.ASCII
)
# java.net.IDN 的标签分隔符
_IDN_DOTS = re.compile("[.\u3002\uff0e\uff61]")


def idn_ascii_length(domain: str) -> int | None:
    """`java.net.IDN.toASCII(domain)`（flag 0：不允许 Unicode 3.2 未分配码位、不用 STD3 规则）结果的长度；抛
    IllegalArgumentException 时为 None。nameprep、punycode、标签 1..63 由标准库 IDNA 2003 编解码完成；只有一个分隔符
    时 Java 按根标签返回 `.`。"""
    if len(domain) == 1 and _IDN_DOTS.fullmatch(domain):
        return 1
    for label in _IDN_DOTS.split(domain):
        if not label.isascii() and any(stringprep.in_table_a1(char) for char in label):
            return None
    try:
        return len(domain.encode("idna"))
    except UnicodeError:
        return None


def is_email(value: str) -> bool:
    """Hibernate Validator 8.0.3 AbstractEmailValidator：空串合法；按最后一个 @ 拆开，本地部分不超过 64 个 UTF-16
    码元并整串匹配；域名按 DomainNameUtil#isValidEmailDomainAddress：不以 `.` 结尾、IDN.toASCII 成功且不超过 255，
    再整串匹配主机名、`[IPv4]` 或 `[IPv6:地址]`。"""
    if value == "":
        return True
    at = value.rfind("@")
    if at < 0:
        return False
    local, domain = value[:at], value[at + 1 :]
    if utf16_length(local) > 64 or _EMAIL_LOCAL.fullmatch(local) is None:
        return False
    if domain.endswith("."):
        return False
    length = idn_ascii_length(domain)
    if length is None or length > 255:
        return False
    return _EMAIL_DOMAIN.fullmatch(domain) is not None


@dataclass(frozen=True)
class Email(Rule):
    """@Email：null 视为合法。"""

    message: str

    def check(self, value: Any) -> str | None:
        if value is None:
            return None
        return None if is_email(value) else self.message


@dataclass(frozen=True)
class Length(Rule):
    """Hibernate @Length：null 视为合法，按 UTF-16 码元计数。"""

    min: int
    max: int
    message: str

    def check(self, value: Any) -> str | None:
        if value is None:
            return None
        return None if self.min <= utf16_length(value) <= self.max else self.message


@dataclass(frozen=True)
class Pattern(Rule):
    """@Pattern：null 视为合法，整串匹配（Matcher#matches）。"""

    regexp: str
    message: str

    def check(self, value: Any) -> str | None:
        if value is None:
            return None
        return None if full_match_ascii(self.regexp, value) else self.message


def full_match_ascii(regexp: str, value: str) -> bool:
    """java.util.regex 的 Matcher#matches：整串匹配；`\\d`、`\\w`、`\\s`、`\\b` 只认 ASCII（Java 默认不开
    UNICODE_CHARACTER_CLASS，Python 默认按 Unicode）。"""
    return re.fullmatch(regexp, value, re.ASCII) is not None


# yudao ValidationUtils.PATTERN_MOBILE
MOBILE_PATTERN = (
    r"^(?:(?:\+|00)86)?1(?:(?:3[\d])|(?:4[0,1,4-9])|(?:5[0-3,5-9])|(?:6[2,5-7])|(?:7[0-8])|(?:8[\d])"
    r"|(?:9[0-3,5-9]))\d{8}$"
)


@dataclass(frozen=True)
class Mobile(Rule):
    """yudao @Mobile：null 与空串合法，否则须匹配手机号正则（ValidationUtils#isMobile）。"""

    message: str

    def check(self, value: Any) -> str | None:
        if value is None or value == "":
            return None
        return None if full_match_ascii(MOBILE_PATTERN, value) else self.message


_JAVA_URL_HANDLED = ("http", "https", "ftp", "file", "jrt")


def is_java_url(spec: str) -> bool:
    """`new java.net.URL(spec)` 是否成功（Hibernate @URL 的 URLValidator 先这样解析，失败即不通过）。只覆盖 JDK 内置
    协议与 URLStreamHandler#parseURL 的出错分支，与 Go 参照 javaURLValid 一致：
    - 去掉首尾 <= U+0020 的字符与可选的 `url:` 前缀；`#` 之后是片段，不参与解析；
    - 协议是第一个 `/` 之前、`:` 之前的部分（ASCII 字母开头，其后字母、数字、`+`、`-`、`.`），不区分大小写，须为
      http、https、ftp、file、jar、mailto、jrt 之一；
    - jar：须含 `!/`，`!/` 之前的部分本身是合法 URL；mailto：不再检查；
    - 其余：协议后以 `//` 开头（不是 `////`）时取到下一个 `/` 或 `?` 为 authority：含多个 `@` 时不解析主机；`[` 开头
      须有 `]`（下标大于 2）且中间是 IPv6 地址，`]` 之后只能是 `:端口`；端口按 Integer.parseInt，为空时是 -1。"""
    spec = trim_control(spec)
    if spec[:4].lower() == "url:":
        spec = spec[4:]
    spec = spec.split("#", 1)[0]
    colon = next((index for index, ch in enumerate(spec) if ch in ":/"), -1)
    if colon < 0 or spec[colon] != ":" or not _java_protocol(spec[:colon]):
        return False
    protocol = spec[:colon].lower()
    if protocol in _JAVA_URL_HANDLED:
        return _java_authority(spec[colon + 1 :])
    if protocol == "jar":
        index = spec.find("!/")
        return index >= 0 and is_java_url(spec[colon + 1 : index])
    return protocol == "mailto"


def _java_protocol(protocol: str) -> bool:
    if not protocol or not ("a" <= protocol[0].lower() <= "z" and protocol[0].isascii()):
        return False
    return all(ch.isascii() and (ch.isalnum() or ch in ".+-") for ch in protocol)


def _java_authority(rest: str) -> bool:
    rest = rest.split("?", 1)[0]
    if rest.startswith("////") or not rest.startswith("//"):
        return True
    authority = rest[2:].split("/", 1)[0]
    host = authority
    if "@" in authority:
        if authority.count("@") > 1:
            return True
        host = authority[authority.index("@") + 1 :]
    port = ""
    if host.startswith("["):
        end = host.find("]")
        if end <= 2:
            return False
        try:
            ipaddress.IPv6Address(host[1:end])
        except ValueError:
            return False
        tail = host[end + 1 :]
        if tail:
            if tail[0] != ":":
                return False
            port = tail[1:]
    elif ":" in host:
        port = host[host.index(":") + 1 :]
    if port == "":
        return True
    value = parse_decimal_int(port, -(2**31), 2**31 - 1)
    return value is not None and value >= -1


@dataclass(frozen=True)
class Url(Rule):
    """Hibernate @URL：null 与空串合法，否则须能按 java.net.URL 解析。"""

    message: str

    def check(self, value: Any) -> str | None:
        if value is None or value == "":
            return None
        return None if is_java_url(value) else self.message


@dataclass(frozen=True)
class Each(Rule):
    """集合成员上的约束（`List<@NotEmpty @URL String>`）：集合为 null 时合法；成员按顺序逐个检查，每个成员在第一个
    不满足的约束处停下，返回第一个违规成员的文案（Java 不保证多个违规时取哪一条）。"""

    rules: tuple[Rule, ...]

    def check(self, value: Any) -> str | None:
        if value is None:
            return None
        for item in value:
            for rule in self.rules:
                message = rule.check(item)
                if message is not None:
                    return message
        return None


@dataclass(frozen=True)
class Min(Rule):
    """@Min(value)：null 视为合法，整数小于下限时违规。"""

    value: int
    message: str

    def check(self, value: Any) -> str | None:
        return self.message if value is not None and value < self.value else None


@dataclass(frozen=True)
class Max(Rule):
    """@Max(value)：null 视为合法，整数大于上限时违规。"""

    value: int
    message: str

    def check(self, value: Any) -> str | None:
        return self.message if value is not None and value > self.value else None


@dataclass(frozen=True)
class InEnum(Rule):
    """yudao @InEnum：null 视为合法；文案默认「必须在指定范围 {value}」，`{value}` 换成 `[取值, ...]`。"""

    values: tuple[int, ...]
    message: str = "必须在指定范围 {value}"

    def check(self, value: Any) -> str | None:
        if value is None or value in self.values:
            return None
        return self.message.replace("{value}", "[" + ", ".join(str(item) for item in self.values) + "]")


_ASSERT_ATTR = "__yudao_assert_true__"
F = TypeVar("F", bound=Callable[..., bool])


def assert_true(message: str) -> Callable[[F], F]:
    """标记 VO 上返回 bool 的方法，对应 Java `@AssertTrue(message = ...)`。"""

    def decorate(function: F) -> F:
        setattr(function, _ASSERT_ATTR, message)
        return function

    return decorate


def rules_of(metadata: Iterable[Any]) -> list[Rule]:
    return [item for item in metadata if isinstance(item, Rule)]


def first_violation(model: BaseModel) -> str | None:
    for name, info in type(model).model_fields.items():
        value = getattr(model, name)
        for rule in rules_of(info.metadata):
            message = rule.check(value)
            if message is not None:
                return message
    # 父类在前、各类按定义顺序（vars 保留声明顺序）
    for klass in reversed(type(model).__mro__):
        for method in vars(klass).values():
            message = getattr(method, _ASSERT_ATTR, None)
            if message is not None and not method(model):
                return str(message)
    return None


def all_violations(model: BaseModel) -> list[str]:
    """ValidationUtils#validate 抛出的 ConstraintViolationException 的各条违规「属性路径: 文案」：字段按声明顺序、
    同一字段按约束顺序全部列出（Hibernate Validator 的顺序不固定，这里按声明顺序，同 Go 参照 `web.Violations`），
    之后是 `@assert_true` 方法（属性名去掉 is 前缀）。属性名是 Java 的字段名（camelCase）。"""
    parts: list[str] = []
    for name, info in type(model).model_fields.items():
        value = getattr(model, name)
        for rule in rules_of(info.metadata):
            message = rule.check(value)
            if message is not None:
                parts.append(f"{to_camel(name)}: {message}")
    for klass in reversed(type(model).__mro__):
        for attr, method in vars(klass).items():
            message = getattr(method, _ASSERT_ATTR, None)
            if message is not None and not method(model):
                parts.append(f"{to_camel(attr.removeprefix('is_'))}: {message}")
    return parts


def validate(model: BaseModel) -> None:
    """校验失败时抛出 400「请求参数不正确:文案」。"""
    message = first_violation(model)
    if message is not None:
        raise invalid_param(message)
