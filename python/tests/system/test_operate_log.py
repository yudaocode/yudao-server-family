"""操作日志写入的列。"""

from datetime import datetime
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.framework.operatelog import OperateRecord, OperateRequest
from app.system.logger import operate_log


async def written(
    monkeypatch: pytest.MonkeyPatch, request: OperateRequest, records: list[OperateRecord]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    async def insert_row(_session: Any, stmt: Any) -> int:
        rows.append(stmt.compile().params)
        return len(rows)

    monkeypatch.setattr(operate_log, "insert_returning_id", insert_row)
    database = MagicMock()
    database.now.return_value = datetime(2026, 12, 23)
    database.session.return_value.__aenter__.return_value = MagicMock()
    await operate_log.OperateLogService(database).create_operate_logs(3, request, records)
    return rows


async def test_audit_columns_are_operator(monkeypatch: pytest.MonkeyPatch) -> None:
    """creator、updater 写操作人：Java 启动完整应用实跑，异步写入的两列都等于 user_id。"""
    request = OperateRequest(7, 2, "POST", "/admin-api/system/role/create", "127.0.0.1", "ua")
    records = [OperateRecord("SYSTEM 角色", "创建角色", 1, "a"), OperateRecord("SYSTEM 用户", "创建用户", 2, "b")]
    rows = await written(monkeypatch, request, records)
    columns = ("user_id", "tenant_id", "creator", "updater")
    assert [tuple(row[name] for name in columns) for row in rows] == [(7, 3, "7", "7")] * 2


async def test_overlong_text_is_not_truncated(monkeypatch: pytest.MonkeyPatch) -> None:
    """超出列宽的文本原样交给数据库，由数据库拒绝。Java 实跑：内容、扩展 2001，地址 256，IP 51，UA 513 时日志丢失。"""
    request = OperateRequest(7, 2, "POST", "u" * 256, "1" * 51, "a" * 513)
    record = OperateRecord("SYSTEM 角色", "创建角色", 1, "x" * 2001, "e" * 2001)
    (row,) = await written(monkeypatch, request, [record])
    columns = ("action", "extra", "request_url", "user_ip", "user_agent")
    assert [len(row[name]) for name in columns] == [2001, 2001, 256, 51, 513]
