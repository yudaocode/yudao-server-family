"""对应 Tika 的 `Patterns`：按文件名识别类型。

匹配顺序是整名精确匹配、`*.ext` 扩展名（最长优先）、复杂 glob/正则（按长度降序）。
"""

from __future__ import annotations

import re
import sys
from functools import cmp_to_key

from .mime_type import MimeType
from .regex_utils import compile_matches
from .registry import MediaTypeRegistry
from .string_utils import from_utf16_units, java_compare, java_length, utf16_units

_GLOB_SPECIALS = frozenset("*?[")
# Patterns.compile 里需要加反斜杠转义的正则元字符
_GLOB_ESCAPED = frozenset("\\[]^.-$+(){}|")


class GlobEntry:
    """一条复杂 glob：key 是 Java 正则文本（用于排序与冲突判断），regex 是它的 Python 等价物。"""

    __slots__ = ("key", "regex", "type")

    def __init__(self, key: str, regex: re.Pattern[str], mime_type: MimeType) -> None:
        self.key = key
        self.regex = regex
        self.type = mime_type


class Patterns:
    def __init__(self, registry: MediaTypeRegistry) -> None:
        self.registry = registry
        self.names: dict[str, MimeType] = {}
        self.extensions: dict[str, MimeType] = {}
        self.globs: dict[str, GlobEntry] = {}
        # 对应 Java 的 TreeMap<String, MimeType>(LengthComparator)，在载入结束后排序一次
        self.sorted_globs: list[GlobEntry] = []
        self.min_ext_len = sys.maxsize
        self.max_ext_len = 0

    def add(self, pattern: str, is_java_regex: bool, mime_type: MimeType) -> None:
        """对应 Patterns.add：is_java_regex 为真时按正则登记；否则无通配符的是文件名，形如 `*.ext` 的是扩展名，
        其它通配符先编译成正则。同名冲突时更具体（子类型）的覆盖父类型，无法判断时报错。"""
        if is_java_regex:
            self._add_glob(pattern, mime_type)
        elif not any(c in _GLOB_SPECIALS for c in pattern):
            self._add_name(pattern, mime_type)
        elif pattern.startswith("*") and not any(c in _GLOB_SPECIALS for c in pattern[1:]):
            ext = pattern[1:]
            self._add_extension(ext, mime_type)
            mime_type.add_extension(ext)
        else:
            self._add_glob(compile_glob(pattern), mime_type)

    def _replaceable(self, previous: MimeType | None, mime_type: MimeType) -> tuple[bool, bool]:
        if previous is None or self.registry.is_specialization_of(previous.type, mime_type.type):
            return True, False
        if previous is mime_type or self.registry.is_specialization_of(mime_type.type, previous.type):
            return False, True
        return False, False

    def _add_name(self, name: str, mime_type: MimeType) -> None:
        replace, ignore = self._replaceable(self.names.get(name), mime_type)
        if replace:
            self.names[name] = mime_type
        elif not ignore:
            raise ValueError(f"filetype: Conflicting name pattern: {name}")

    def _add_extension(self, ext: str, mime_type: MimeType) -> None:
        replace, ignore = self._replaceable(self.extensions.get(ext), mime_type)
        if replace:
            self.extensions[ext] = mime_type
            n = java_length(ext)
            self.min_ext_len = min(self.min_ext_len, n)
            self.max_ext_len = max(self.max_ext_len, n)
        elif not ignore:
            raise ValueError(f"filetype: Conflicting extension pattern: {ext}")

    def _add_glob(self, glob: str, mime_type: MimeType) -> None:
        entry = self.globs.get(glob)
        replace, ignore = self._replaceable(entry.type if entry else None, mime_type)
        if replace:
            if entry is not None:
                entry.type = mime_type
            else:
                self.globs[glob] = GlobEntry(glob, compile_matches(glob), mime_type)
        elif not ignore:
            raise ValueError(f"filetype: Conflicting glob pattern: {glob}")

    def finish(self) -> None:
        """全部登记完成后固定 glob 的匹配顺序：键更长的在前，等长按字典序。"""

        def compare(a: GlobEntry, b: GlobEntry) -> int:
            diff = java_length(b.key) - java_length(a.key)
            return diff if diff != 0 else java_compare(a.key, b.key)

        self.sorted_globs = sorted(self.globs.values(), key=cmp_to_key(compare))

    def matches(self, name: str) -> MimeType | None:
        """对应 Patterns.matches：没有匹配返回 None。"""
        found = self.names.get(name)
        if found is not None:
            return found
        if self.extensions:
            units = utf16_units(name) if not name.isascii() else None
            total = len(name) if units is None else len(units)
            for n in range(min(self.max_ext_len, total), self.min_ext_len - 1, -1):
                if units is None:
                    suffix = name[total - n :]
                else:
                    # 按 UTF-16 码元取后缀：切在代理对中间时得到孤立代理项，与 Java 的 substring 一致
                    suffix = from_utf16_units(units[total - n :])
                found = self.extensions.get(suffix)
                if found is not None:
                    return found
        for entry in self.sorted_globs:
            if entry.regex.match(name) is not None:
                return entry.type
        return None


def compile_glob(glob: str) -> str:
    """对应 Patterns.compile：通配符转 Java 正则，`?` 是任意单字符，`*` 是任意串，正则元字符转义，首尾加 \\A \\z。"""
    parts = [r"\A"]
    for ch in glob:
        if ch == "?":
            parts.append(".")
        elif ch == "*":
            parts.append(".*")
        elif ch in _GLOB_ESCAPED:
            parts.append("\\" + ch)
        else:
            parts.append(ch)
    parts.append(r"\z")
    return "".join(parts)
