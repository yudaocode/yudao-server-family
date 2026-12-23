"""操作日志写入的列。"""

from datetime import datetime
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.framework.operatelog import OperateRecord, OperateRequest
from app.system.logger import operate_log


async def test_audit_columns_are_operator(monkeypatch: pytest.MonkeyPatch) -> None:
    """creator、updater 写操作人：Java 启动完整应用实跑，异步写入的两列都等于 user_id。"""
    rows: list[dict[str, Any]] = []

    async def insert_row(_session: Any, stmt: Any) -> int:
        rows.append(stmt.compile().params)
        return len(rows)

    monkeypatch.setattr(operate_log, "insert_returning_id", insert_row)
    database = MagicMock()
    database.now.return_value = datetime(2026, 12, 23)
    database.session.return_value.__aenter__.return_value = MagicMock()
    request = OperateRequest(7, 2, "POST", "/admin-api/system/role/create", "127.0.0.1", "ua")
    records = [OperateRecord("SYSTEM 角色", "创建角色", 1, "a"), OperateRecord("SYSTEM 用户", "创建用户", 2, "b")]
    await operate_log.OperateLogService(database).create_operate_logs(3, request, records)
    columns = ("user_id", "tenant_id", "creator", "updater")
    assert [tuple(row[name] for name in columns) for row in rows] == [(7, 3, "7", "7")] * 2
