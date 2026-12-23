"""操作日志的数据与写入，对应 Java `@LogRecord`（mzt-biz-log 3.0.6）与 yudao LogRecordServiceImpl。

业务 service 在事务内只生成 `OperateRecord`，最外层 service 确认提交成功后再交给 `OperateLogWriter` 写入；回滚时
不写。写入失败（包括超出列宽）只记日志，不影响已提交的业务结果（Java 由 mzt-biz-log 在方法返回后异步写入）。应用装配时
写入器包一层`PostCommitLogWriter`：提交后请求被取消也照常写一次，停机时排空。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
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
    PostCommitTasks#drain 有界地等待。多条日志逐条写入、各自提交，一条失败不影响其它（Java 每条单独异步写入）。写入失败
    在任务内只记日志，不会在请求已取消时成为无人取回的任务异常。"""

    def __init__(self, writer: OperateLogWriter, tasks: PostCommitTasks) -> None:
        self._writer = writer
        self._tasks = tasks

    async def create_operate_logs(
        self, tenant_id: int, request: OperateRequest, records: Sequence[OperateRecord]
    ) -> None:
        await self._tasks.run(self._write_each(tenant_id, request, records))

    async def _write_each(self, tenant_id: int, request: OperateRequest, records: Sequence[OperateRecord]) -> None:
        for record in records:
            await _write_logged(self._writer, tenant_id, request, (record,))


async def dispatch(
    writer: OperateLogWriter | None, tenant_id: int | None, request: OperateRequest, *records: OperateRecord
) -> None:
    """提交成功后写入操作日志，失败只记日志。没有租户或匿名请求不写：Java fillUserFields 留空 userId，异步写入
    违反 user_id 的 NOT NULL 而失败，不留记录。"""
    if writer is None or tenant_id is None or not records or request.user_id is None:
        return
    await _write_logged(writer, tenant_id, request, records)
