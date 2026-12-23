"""启动时的只读结构检查：应用不建表、不改表，缺表或缺列时拒绝启动。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import Column, Table, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.db.db_type import ORACLE, POSTGRESQL, SQLSERVER


class SchemaCheckError(RuntimeError):
    """启动检查发现缺表或缺列。信息只含表名、列名，可以写进启动日志。"""


def columns(table: Table, names: Sequence[str]) -> list[Column[Any]]:
    return [table.c[name] for name in names]


async def check_columns(session: AsyncSession, required: Mapping[str, Sequence[str]]) -> None:
    """启动时只读检查所需的表和列，缺失时抛出 SchemaCheckError（应用不建表、不改表）。"""
    kind = session.get_bind().dialect.name
    if kind == ORACLE:
        # Oracle 没有 information_schema；user_tab_columns 是当前用户自己的表
        sql = "SELECT table_name, column_name FROM user_tab_columns"
    elif kind == SQLSERVER:
        # 大写：库的排序规则区分大小写时，系统视图名与列名也区分
        sql = "SELECT TABLE_NAME, COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = SCHEMA_NAME()"
    else:
        schema = "current_schema()" if kind == POSTGRESQL else "DATABASE()"
        sql = f"SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = {schema}"
    result = await session.execute(text(sql))
    # 按位置解包：SQLAlchemy 2 的 Row 自带 `t` 等属性，按列别名取值会被遮住
    present = {f"{str(table).lower()}.{str(column).lower()}" for table, column in result}
    missing = sorted(
        f"{table}.{name}" for table, names in required.items() for name in names if f"{table}.{name}" not in present
    )
    if missing:
        raise SchemaCheckError("数据库缺少所需的表或列: " + ", ".join(missing))
