"""对应 Tika 的 `Clause`、`Magic`、`MagicMatch`、`AndClause`、`OrClause`、`MinShouldMatchClause`。"""

from __future__ import annotations

from typing import Protocol

from .magic_detector import MagicDetector
from .media_type import OCTET_STREAM_TYPE, MediaType
from .mime_type import MimeType
from .string_utils import java_compare


class Clause(Protocol):
    """对文件头部字节求值的匹配条件。"""

    def eval(self, data: bytes) -> bool: ...

    def size(self) -> int: ...

    def description(self) -> str: ...


class Magic:
    """某个类型的一条 magic 规则，带优先级。"""

    __slots__ = ("clause", "priority", "text", "type")

    def __init__(self, mime_type: MimeType, priority: int, clause: Clause) -> None:
        self.type = mime_type
        self.priority = priority
        self.clause = clause
        self.text = f"[{priority}/{clause.description()}]"

    def eval(self, data: bytes) -> bool:
        return self.clause.eval(data)

    def size(self) -> int:
        return self.clause.size()


def compare_magic(a: Magic, o: Magic) -> int:
    """对应 Magic.compareTo：优先级高的在前，其次长度大的在前，再按类型名、描述串倒序。"""
    diff = o.priority - a.priority
    if diff == 0:
        diff = o.size() - a.size()
    if diff == 0:
        diff = java_compare(o.type.name, a.type.name)
    if diff == 0:
        diff = java_compare(o.text, a.text)
    return diff


class MagicMatch:
    """一条 `<match>`，由 MagicDetector 求值。"""

    __slots__ = ("detector", "kind", "mask", "media_type", "offset", "value")

    def __init__(
        self,
        media_type: MediaType,
        kind: str,
        offset: str | None,
        value: str | None,
        mask: str | None,
        detector: MagicDetector,
    ) -> None:
        self.media_type = media_type
        self.kind = kind
        self.offset = offset
        self.value = value
        self.mask = mask
        self.detector = detector

    def eval(self, data: bytes) -> bool:
        """detector 命中时返回的是这条 magic 自己的类型，Java 用 `!= MediaType.OCTET_STREAM` 判断是否命中，
        所以类型本身就是 application/octet-stream 的 magic（如 host16 0x1F1F）永远不会命中。"""
        return self.detector.matches(data) and not self.media_type.equals(OCTET_STREAM_TYPE)

    def size(self) -> int:
        return self.detector.get_length()

    def description(self) -> str:
        return " ".join(
            (
                self.media_type.text,
                self.kind,
                _nullable(self.offset),
                _nullable(self.value),
                _nullable(self.mask),
            )
        )


def _nullable(value: str | None) -> str:
    return "null" if value is None else value


def _join(clauses: list[Clause]) -> str:
    """对应 Java List 的 toString：`[a, b]`。"""
    return "[" + ", ".join(c.description() for c in clauses) + "]"


class AndClause:
    """全部满足。"""

    def __init__(self, clauses: list[Clause]) -> None:
        self.clauses = clauses

    def eval(self, data: bytes) -> bool:
        return all(c.eval(data) for c in self.clauses)

    def size(self) -> int:
        return sum(c.size() for c in self.clauses)

    def description(self) -> str:
        return "and" + _join(self.clauses)


class OrClause:
    """任一满足。"""

    def __init__(self, clauses: list[Clause]) -> None:
        self.clauses = clauses

    def eval(self, data: bytes) -> bool:
        return any(c.eval(data) for c in self.clauses)

    def size(self) -> int:
        return max((c.size() for c in self.clauses), default=0)

    def description(self) -> str:
        return "or" + _join(self.clauses)


class MinShouldMatchClause:
    """至少 min 条满足。"""

    def __init__(self, minimum: int, clauses: list[Clause]) -> None:
        self.min = minimum
        self.clauses = clauses

    def eval(self, data: bytes) -> bool:
        matches = 0
        for c in self.clauses:
            if c.eval(data):
                matches += 1
                if matches >= self.min:
                    return True
        return False

    def size(self) -> int:
        return max((c.size() for c in self.clauses), default=0)

    def description(self) -> str:
        return f"minShouldMatch (min: {self.min}) {_join(self.clauses)}"
