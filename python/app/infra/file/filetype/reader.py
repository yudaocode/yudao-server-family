"""对应 Tika 的 `MimeTypesReader`：把 tika-mimetypes.xml 读入 `MimeTypes`。

Java 用非命名空间感知的 SAX 解析，按 qName 处理 mime-type、alias、sub-class-of、glob、root-XML、magic、match 等元素；
这里用标准库 ElementTree 的 start/end 事件按同样的顺序处理，嵌套的 `<match>` 用 `ClauseRecord` 栈还原为
`AndClause`、`OrClause`、`MinShouldMatchClause`。
"""

from __future__ import annotations

import io
from typing import TYPE_CHECKING
from xml.etree import ElementTree

from .clause import AndClause, Clause, Magic, MagicMatch, MinShouldMatchClause, OrClause
from .magic_detector import parse_magic_detector
from .media_type import parse_media_type
from .mime_type import MimeType

if TYPE_CHECKING:
    from .mime_types import MimeTypes


class _MinShouldMatchVal:
    """对应 MimeTypesReader.MinShouldMatchVal：只在 stop 时换成真正的 MinShouldMatchClause。"""

    def __init__(self, val: int) -> None:
        self.val = val


class _ClauseRecord:
    """对应 MimeTypesReader.ClauseRecord。"""

    def __init__(self, parent: _ClauseRecord | None, clause: Clause | _MinShouldMatchVal | None) -> None:
        self.parent = parent
        self.clause = clause
        self.subclauses: list[Clause] | None = None


class MimeTypesReader:
    def __init__(self, types: MimeTypes) -> None:
        self.types = types
        self.typ: MimeType | None = None
        self.priority = 0
        self.current: _ClauseRecord | None = None

    def read(self, data: bytes) -> None:
        for event, element in ElementTree.iterparse(io.BytesIO(data), events=("start", "end")):
            if event == "start":
                self._start_element(element.tag, element.attrib)
            else:
                self._end_element(element.tag)

    def _stop(self, record: _ClauseRecord) -> None:
        """对应 ClauseRecord.stop：有子条件的 match 与子条件组成 And；子条件有多个时先组成 Or。"""
        clause = record.clause
        subclauses = record.subclauses
        result: Clause
        if isinstance(clause, _MinShouldMatchVal):
            if not subclauses:
                raise ValueError("filetype: clauses must be not null with size > 0")
            if clause.val > len(subclauses):
                raise ValueError(f"filetype: min ({clause.val}) cannot be > clauses.size ({len(subclauses)})")
            if clause.val <= 0:
                raise ValueError(f"filetype: min cannot be <= 0: {clause.val}")
            result = MinShouldMatchClause(clause.val, subclauses)
        else:
            assert clause is not None
            if subclauses is not None:
                sub: Clause = subclauses[0] if len(subclauses) == 1 else OrClause(subclauses)
                result = AndClause([clause, sub])
            else:
                result = clause
        parent = record.parent
        if parent is None:
            raise ValueError("filetype: match 不在 magic 内")
        if parent.subclauses is None:
            parent.subclauses = []
        parent.subclauses.append(result)
        self.current = parent

    def _start_element(self, name: str, attrs: dict[str, str]) -> None:
        if self.typ is None:
            if name == "mime-type":
                type_name = attrs.get("type")
                if type_name is None:
                    raise ValueError("filetype: mime-type 缺少 type 属性")
                mime = self.types.for_name_register(type_name)
                self.typ = mime
                mime.interpreted = attrs.get("interpreted") == "true"
            return
        typ = self.typ
        if name == "alias":
            value = attrs.get("type")
            if value is None:
                raise ValueError("filetype: alias 缺少 type 属性")
            alias = parse_media_type(value)
            if alias is None:
                raise ValueError("filetype: alias 非法: " + value)
            self.types.registry.add_alias(typ.type, alias)
        elif name == "sub-class-of":
            value = attrs.get("type")
            if value is None:
                raise ValueError("filetype: sub-class-of 缺少 type 属性")
            parent = parse_media_type(value)
            if parent is None:
                raise ValueError("filetype: sub-class-of 非法: " + value)
            self.types.registry.add_super_type(typ.type, parent)
        elif name == "glob":
            pattern = attrs.get("pattern")
            if pattern is not None:
                is_regex = attrs.get("isregex", "").lower() == "true"
                self.types.patterns.add(pattern, is_regex, typ)
        elif name == "root-XML":
            typ.add_root_xml(attrs.get("namespaceURI", ""), attrs.get("localName", ""))
        elif name == "match":
            min_should = attrs.get("minShouldMatch")
            if min_should is not None:
                self.current = _ClauseRecord(self.current, _MinShouldMatchVal(int(min_should)))
                return
            kind = attrs.get("type", "string")
            offset, value, mask = attrs.get("offset"), attrs.get("value"), attrs.get("mask")
            detector = parse_magic_detector(typ.type, kind, offset, value, mask)
            self.current = _ClauseRecord(self.current, MagicMatch(typ.type, kind, offset, value, mask, detector))
        elif name == "magic":
            self.priority = 50
            priority = attrs.get("priority")
            if priority:
                self.priority = int(priority)
            self.current = _ClauseRecord(self.current, None)

    def _end_element(self, name: str) -> None:
        typ = self.typ
        if typ is None:
            return
        if name == "mime-type":
            self.typ = None
        elif name == "match":
            assert self.current is not None
            self._stop(self.current)
        elif name == "magic":
            assert self.current is not None
            for clause in self.current.subclauses or []:
                typ.add_magic(Magic(typ, self.priority, clause))
            self.current = None
