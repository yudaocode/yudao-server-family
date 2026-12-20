"""操作日志的字段差异，对应 Java `@DiffLogField`（mzt-biz-log 3.0.6）。

差异文案取 mzt-biz-log 的默认模板（项目没有覆盖 `mzt.log.record`）：
- 修改：`【字段】从【旧】修改为【新】`；旧值为空：`【字段】从【空】修改为【新】`；新值为空：`删除了【字段】：【旧】`；
- 集合：`【字段】添加了【a，b】`、`【字段】删除了【x】`、`【字段】添加了【a】删除了【x】`；
- 字段之间用 `；` 分隔，字段顺序按 Java 属性名的字母序（java-object-diff 按 Introspector 遍历）。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field


@dataclass(slots=True)
class _Entry:
    prop: str
    name: str
    scalar: bool
    old: str | None = None
    new: str | None = None
    old_shown: str = ""
    new_shown: str = ""
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()


@dataclass(slots=True)
class Diff:
    """字段差异的收集器。"""

    _entries: list[_Entry] = field(default_factory=list)

    def scalar(self, prop: str, name: str, old: str | None, new: str | None) -> Diff:
        """普通字段：old、new 是原始值（用于比较），按原样显示；None 表示 null。"""
        return self.scalar_shown(prop, name, old, new, old or "", new or "")

    def scalar_shown(
        self, prop: str, name: str, old: str | None, new: str | None, old_shown: str, new_shown: str
    ) -> Diff:
        """带解析函数的字段（如部门编号显示为部门名）：比较原始值，显示解析后的值。"""
        self._entries.append(_Entry(prop, name, True, old, new, old_shown, new_shown))
        return self

    def collection(self, prop: str, name: str, added: Sequence[str], removed: Sequence[str]) -> Diff:
        """集合字段：added、removed 是已解析的显示值。"""
        self._entries.append(_Entry(prop, name, False, added=tuple(added), removed=tuple(removed)))
        return self

    def text(self) -> str:
        """差异文案，没有变化时为空串。"""
        parts: list[str] = []
        for entry in sorted(self._entries, key=lambda item: item.prop):
            if entry.scalar:
                if entry.old == entry.new:
                    continue
                if entry.old is None:
                    parts.append(f"【{entry.name}】从【空】修改为【{entry.new_shown}】")
                elif entry.new is None:
                    parts.append(f"删除了【{entry.name}】：【{entry.old_shown}】")
                else:
                    parts.append(f"【{entry.name}】从【{entry.old_shown}】修改为【{entry.new_shown}】")
                continue
            # LogRecordProperties#formatList 按拼好的文本判断是否为空
            added, removed = _list_content(entry.added), _list_content(entry.removed)
            if added and removed:
                parts.append(f"【{entry.name}】添加了【{added}】删除了【{removed}】")
            elif added:
                parts.append(f"【{entry.name}】添加了【{added}】")
            elif removed:
                parts.append(f"【{entry.name}】删除了【{removed}】")
        return "；".join(parts)


def _list_content(items: Sequence[str]) -> str:
    """DefaultDiffItemsToLogContentService#listToContent：元素后各接一个 `，`，再去掉末尾的一个。"""
    text = "".join(item + "，" for item in items)
    return text.removesuffix("，")
