"""system_oauth2_client 的读写。OAuth2ClientDO 标注 @TenantIgnore，没有 tenant_id 列，不经 TenantScope。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import RowMapping, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import (
    audit_values,
    eq_if_present,
    first_mapping,
    insert_returning_id,
    like_if_present,
    mark_deleted_by,
    not_deleted,
    one_mapping,
    paginate,
)
from app.system.models.tables import oauth2_client as table


async def select_by_id(session: AsyncSession, client_id: int) -> RowMapping | None:
    stmt = select(table).where(not_deleted(table), table.c.id == client_id).limit(1)
    return await first_mapping(session, stmt)


async def select_by_client_id(session: AsyncSession, client_id: str) -> RowMapping | None:
    """OAuth2ClientMapper#selectByClientId（selectOne）：client_id 只有普通索引，多于一行未删除的记录时按系统异常。"""
    return await one_mapping(session, select(table).where(not_deleted(table), table.c.client_id == client_id))


async def select_page(
    session: AsyncSession, page: PageParam, name: str | None, status: int | None
) -> PageResult[RowMapping]:
    """OAuth2ClientMapper#selectPage：likeIfPresent name，eqIfPresent status，按 id 倒序。"""
    stmt = select(table).where(
        not_deleted(table), like_if_present(table.c.name, name), eq_if_present(table.c.status, status)
    )
    return await paginate(session, stmt, [table.c.id.desc()], page)


async def insert_client(session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(table).values(row))


async def update_by_id(
    session: AsyncSession, client_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    stmt = (
        update(table)
        .where(not_deleted(table), table.c.id == client_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_by_ids(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    """deleteById、deleteByIds：逻辑删除，同时写 updater、update_time；空集合不执行。"""
    if not ids:
        return
    await session.execute(mark_deleted_by(table, now, operator, table.c.id.in_(list(ids))))
