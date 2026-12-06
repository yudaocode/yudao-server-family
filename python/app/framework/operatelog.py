"""操作日志的数据与字段差异，对应 Java `@LogRecord`（mzt-biz-log 3.0.6）、`@DiffLogField` 与 yudao
LogRecordServiceImpl。

业务 service 在事务内只生成 `OperateRecord`，最外层 service 确认提交成功后再交给 `OperateLogWriter` 写入；回滚时
不写。写入失败只记日志，不影响已提交的业务结果（Java 由 mzt-biz-log 在方法返回后异步写入）。应用装配时写入器包一层
`PostCommitLogWriter`：提交后请求被取消也照常写一次，停机时排空。

差异文案取 mzt-biz-log 的默认模板（项目没有覆盖 `mzt.log.record`）：
- 修改：`【字段】从【旧】修改为【新】`；旧值为空：`【字段】从【空】修改为【新】`；新值为空：`删除了【字段】：【旧】`；
- 集合：`【字段】添加了【a，b】`、`【字段】删除了【x】`、`【字段】添加了【a】删除了【x】`；
- 字段之间用 `；` 分隔，字段顺序按 Java 属性名的字母序（java-object-diff 按 Introspector 遍历）。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from app.framework.tasks import PostCommitTasks

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class OperateRecord:
    """一条待写入的操作日志中由 @LogRecord 决定的部分。"""

    type: str
    sub_type: str
    biz_id: int
    action: str
    extra: str = ""


@dataclass(frozen=True, slots=True)
class OperateRequest:
    """操作人与请求信息（LogRecordServiceImpl#fillUserFields、fillRequestFields）；匿名时 user_id 为 None。"""

    user_id: int | None
    user_type: int
    method: str
    url: str
    user_ip: str
    user_agent: str


class OperateLogWriter(Protocol):
    async def create_operate_logs(
        self, tenant_id: int, request: OperateRequest, records: Sequence[OperateRecord]
    ) -> None: ...


async def _write_logged(
    writer: OperateLogWriter, tenant_id: int, request: OperateRequest, records: Sequence[OperateRecord]
) -> None:
    try:
        await writer.create_operate_logs(tenant_id, request, records)
    except Exception:
        logger.exception("写入操作日志失败", extra={"url": request.url, "count": len(records)})


class PostCommitLogWriter:
    """把操作日志写入交给 PostCommitTasks：业务事务已提交后，请求被取消（客户端断开）时写入照常执行一次，停机时由
    PostCommitTasks#drain 有界地等待。写入失败在任务内只记日志，不会在请求已取消时成为无人取回的任务异常。"""

    def __init__(self, writer: OperateLogWriter, tasks: PostCommitTasks) -> None:
        self._writer = writer
        self._tasks = tasks

    async def create_operate_logs(
        self, tenant_id: int, request: OperateRequest, records: Sequence[OperateRecord]
    ) -> None:
        await self._tasks.run(_write_logged(self._writer, tenant_id, request, records))


async def dispatch(
    writer: OperateLogWriter | None, tenant_id: int | None, request: OperateRequest, *records: OperateRecord
) -> None:
    """提交成功后写入操作日志，失败只记日志。没有租户或匿名请求不写：Java fillUserFields 留空 userId，异步写入
    违反 user_id 的 NOT NULL 而失败，不留记录。"""
    if writer is None or tenant_id is None or not records or request.user_id is None:
        return
    await _write_logged(writer, tenant_id, request, records)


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
