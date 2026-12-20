"""启动时的只读结构检查：应用不建表、不改表，缺表或缺列时拒绝启动。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import Column, Table, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.db.db_type import POSTGRESQL


class SchemaCheckError(RuntimeError):
    """启动检查发现缺表或缺列。信息只含表名、列名，可以写进启动日志。"""


def columns(table: Table, names: Sequence[str]) -> list[Column[Any]]:
    return [table.c[name] for name in names]


async def check_columns(session: AsyncSession, required: Mapping[str, Sequence[str]]) -> None:
    """启动时只读检查所需的表和列，缺失时抛出 SchemaCheckError（应用不建表、不改表）。"""
    schema = "current_schema()" if session.get_bind().dialect.name == POSTGRESQL else "DATABASE()"
    result = await session.execute(
        text(f"SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = {schema}")
    )
    # 按位置解包：SQLAlchemy 2 的 Row 自带 `t` 等属性，按列别名取值会被遮住
    present = {f"{str(table).lower()}.{str(column).lower()}" for table, column in result}
    missing = sorted(
        f"{table}.{name}" for table, names in required.items() for name in names if f"{table}.{name}" not in present
    )
    if missing:
        raise SchemaCheckError("数据库缺少所需的表或列: " + ", ".join(missing))
