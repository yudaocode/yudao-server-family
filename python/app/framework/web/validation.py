"""请求 VO 的校验：约束与 Java 注解的文案写在 schema 字段上（`Annotated[..., NotEmpty("...")]`）。

按字段声明顺序校验，每个字段在第一个不满足的约束处停下；全部字段之后再按声明顺序执行 `@assert_true` 方法
（对应 Java `@AssertTrue`）。返回第一个违规的文案，由调用方包装成「请求参数不正确:文案」。
Java 不保证多个违规时取哪一条，这一取法记在 python/AGENTS.md「与 Java 的差异」。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel

from app.framework.exception import invalid_param


def java_length(value: str) -> int:
    """Java String#length：按 UTF-16 码元计数（增补平面字符算 2）。"""
    return sum(2 if ord(ch) > 0xFFFF else 1 for ch in value)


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
class Length(Rule):
    """Hibernate @Length：null 视为合法，按 UTF-16 码元计数。"""

    min: int
    max: int
    message: str

    def check(self, value: Any) -> str | None:
        if value is None:
            return None
        return None if self.min <= java_length(value) <= self.max else self.message


@dataclass(frozen=True)
class Pattern(Rule):
    """@Pattern：null 视为合法，整串匹配（Matcher#matches）。"""

    regexp: str
    message: str

    def check(self, value: Any) -> str | None:
        if value is None:
            return None
        return None if java_matches(self.regexp, value) else self.message


def java_matches(regexp: str, value: str) -> bool:
    """java.util.regex 的 Matcher#matches：整串匹配；`\\d`、`\\w`、`\\s`、`\\b` 只认 ASCII（Java 默认不开
    UNICODE_CHARACTER_CLASS，Python 默认按 Unicode）。"""
    return re.fullmatch(regexp, value, re.ASCII) is not None


@dataclass(frozen=True)
class InEnum(Rule):
    """yudao @InEnum：null 视为合法；文案「必须在指定范围 [..]」。"""

    values: tuple[int, ...]

    def check(self, value: Any) -> str | None:
        if value is None or value in self.values:
            return None
        return "必须在指定范围 [" + ", ".join(str(item) for item in self.values) + "]"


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


def validate(model: BaseModel) -> None:
    """校验失败时抛出 400「请求参数不正确:文案」。"""
    message = first_violation(model)
    if message is not None:
        raise invalid_param(message)
