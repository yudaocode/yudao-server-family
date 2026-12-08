"""infra_data_source_config 的读写。DataSourceConfigDO 是 @TenantIgnore 实体，没有 tenant_id 列，不经 TenantScope。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import RowMapping, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.db import audit_values, first_mapping, insert_returning_id, mark_deleted_by, not_deleted
from app.infra.models.tables import data_source_config as table


async def select_by_id(session: AsyncSession, config_id: int) -> RowMapping | None:
    stmt = select(table).where(not_deleted(table), table.c.id == config_id).limit(1)
    return await first_mapping(session, stmt)


async def select_list(session: AsyncSession) -> list[RowMapping]:
    stmt = select(table).where(not_deleted(table)).order_by(table.c.id)
    return list((await session.execute(stmt)).mappings())


async def insert_config(session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(table).values(row))


async def update_by_id(
    session: AsyncSession, config_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    stmt = (
        update(table)
        .where(not_deleted(table), table.c.id == config_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_by_ids(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    """deleteById、deleteByIds：逻辑删除，同时写 updater、update_time；空集合不执行。"""
    if not ids:
        return
    await session.execute(mark_deleted_by(table, now, operator, table.c.id.in_(list(ids))))
