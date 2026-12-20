"""system_notice 的读写（带 tenant_id）。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, RowMapping, Select, insert, select, update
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
    paginate,
)
from app.framework.tenant import TenantScope
from app.system.models.tables import notice


def _select(scope: TenantScope, *conditions: ColumnElement[bool]) -> Select[Any]:
    return select(notice).where(scope.where(notice), not_deleted(notice), *conditions)


async def select_by_id(session: AsyncSession, scope: TenantScope, notice_id: int) -> RowMapping | None:
    return await first_mapping(session, _select(scope, notice.c.id == notice_id))


async def select_page(
    session: AsyncSession, scope: TenantScope, page: PageParam, title: str | None, status: int | None
) -> PageResult[RowMapping]:
    """NoticeMapper#selectPage：likeIfPresent title，eqIfPresent status，按 id 倒序。"""
    stmt = _select(scope, like_if_present(notice.c.title, title), eq_if_present(notice.c.status, status))
    return await paginate(session, stmt, [notice.c.id.desc()], page)


async def insert_notice(
    session: AsyncSession, scope: TenantScope, values: dict[str, Any], now: datetime, operator: int | None
) -> int:
    row = {**values, "tenant_id": scope.insert_id(), **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(notice).values(row))


async def update_by_id(
    session: AsyncSession,
    scope: TenantScope,
    notice_id: int,
    values: dict[str, Any],
    now: datetime,
    operator: int | None,
) -> None:
    stmt = (
        update(notice)
        .where(scope.where(notice), not_deleted(notice), notice.c.id == notice_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_by_ids(
    session: AsyncSession, scope: TenantScope, ids: Sequence[int], now: datetime, operator: int | None
) -> None:
    if not ids:
        return
    await session.execute(mark_deleted_by(notice, now, operator, scope.where(notice), notice.c.id.in_(list(ids))))
