"""infra_config 的读写。ConfigDO 是 @TenantIgnore 实体，没有 tenant_id 列，不经 TenantScope。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, RowMapping, Select, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import (
    audit_values,
    between_if_present,
    eq_if_present,
    first_mapping,
    insert_returning_id,
    like_if_present,
    mark_deleted_by,
    not_deleted,
    one_mapping,
    paginate,
)
from app.infra.models.tables import config


def _select(*conditions: ColumnElement[bool]) -> Select[Any]:
    return select(config).where(not_deleted(config), *conditions)


async def select_first(session: AsyncSession, *conditions: ColumnElement[bool]) -> RowMapping | None:
    stmt = _select(*conditions).order_by(config.c.id).limit(1)
    return await first_mapping(session, stmt)


async def select_by_key(session: AsyncSession, key: str) -> RowMapping | None:
    """ConfigMapper#selectByKey 是 selectOne：多于一行时 TooManyResultsException（系统异常）。"""
    return await one_mapping(session, _select(config.c.config_key == key).order_by(config.c.id))


async def select_by_ids(session: AsyncSession, ids: Sequence[int]) -> list[RowMapping]:
    if not ids:
        return []
    stmt = _select(config.c.id.in_(list(ids))).order_by(config.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_page(
    session: AsyncSession,
    page: PageParam,
    name: str | None,
    key: str | None,
    type_: int | None,
    create_time: tuple[datetime | None, datetime | None],
) -> PageResult[RowMapping]:
    """ConfigMapper#selectPage：likeIfPresent name、config_key，eqIfPresent type，
    betweenIfPresent create_time，id 倒序。"""
    stmt = _select(
        like_if_present(config.c.name, name),
        like_if_present(config.c.config_key, key),
        eq_if_present(config.c.type, type_),
        between_if_present(config.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [config.c.id.desc()], page)


async def insert_config(session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(config).values(row))


async def update_by_id(
    session: AsyncSession, config_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    stmt = (
        update(config)
        .where(not_deleted(config), config.c.id == config_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_by_ids(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    if not ids:
        return
    await session.execute(mark_deleted_by(config, now, operator, config.c.id.in_(list(ids))))
