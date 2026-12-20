"""system_dict_type、system_dict_data 的读写。两张表是 @TenantIgnore 的 DictTypeDO、DictDataDO，没有 tenant_id 列，
不经 TenantScope。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, RowMapping, Select, Table, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import (
    audit_values,
    between_if_present,
    eq_if_present,
    insert_returning_id,
    like_if_present,
    mark_deleted_by,
    not_deleted,
    one_mapping,
    paginate,
)
from app.system.models.tables import dict_data, dict_type


def _select(table: Table, *conditions: ColumnElement[bool]) -> Select[Any]:
    return select(table).where(not_deleted(table), *conditions)


async def select_one(session: AsyncSession, table: Table, *conditions: ColumnElement[bool]) -> RowMapping | None:
    """selectById、selectByType、selectByName、selectByDictTypeAndValue（selectOne：多于一行按系统异常）。"""
    return await one_mapping(session, _select(table, *conditions).order_by(table.c.id))


async def select_list(session: AsyncSession, table: Table, *conditions: ColumnElement[bool]) -> list[RowMapping]:
    stmt = _select(table, *conditions).order_by(table.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_type_page(
    session: AsyncSession,
    page: PageParam,
    name: str | None,
    type_: str | None,
    status: int | None,
    create_time: tuple[datetime | None, datetime | None],
) -> PageResult[RowMapping]:
    """DictTypeMapper#selectPage：likeIfPresent name、type，eqIfPresent status，
    betweenIfPresent create_time，id 倒序。"""
    stmt = _select(
        dict_type,
        like_if_present(dict_type.c.name, name),
        like_if_present(dict_type.c.type, type_),
        eq_if_present(dict_type.c.status, status),
        between_if_present(dict_type.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [dict_type.c.id.desc()], page)


async def select_data_page(
    session: AsyncSession, page: PageParam, label: str | None, dict_type_value: str | None, status: int | None
) -> PageResult[RowMapping]:
    """DictDataMapper#selectPage：likeIfPresent label，eqIfPresent dictType、status，按 dict_type、sort 倒序。"""
    stmt = _select(
        dict_data,
        like_if_present(dict_data.c.label, label),
        eq_if_present(dict_data.c.dict_type, dict_type_value),
        eq_if_present(dict_data.c.status, status),
    )
    return await paginate(session, stmt, [dict_data.c.dict_type.desc(), dict_data.c.sort.desc()], page)


async def count_data_by_type(session: AsyncSession, dict_type_value: str) -> int:
    stmt = (
        select(func.count())
        .select_from(dict_data)
        .where(not_deleted(dict_data), dict_data.c.dict_type == dict_type_value)
    )
    return int((await session.execute(stmt)).scalar_one())


async def insert_row(
    session: AsyncSession, table: Table, values: dict[str, Any], now: datetime, operator: int | None
) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(table).values(row))


async def update_by_id(
    session: AsyncSession, table: Table, row_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    stmt = (
        update(table)
        .where(not_deleted(table), table.c.id == row_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def update_type_to_delete(session: AsyncSession, type_id: int, now: datetime) -> None:
    """DictTypeMapper#updateToDelete：`UPDATE system_dict_type SET deleted = 1, deleted_time = ? WHERE id = ?`
    （@Update 手写 SQL，不加逻辑删除条件，也不补 updater、update_time）。"""
    await session.execute(update(dict_type).where(dict_type.c.id == type_id).values(deleted=1, deleted_time=now))


async def delete_data_by_ids(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    if not ids:
        return
    await session.execute(mark_deleted_by(dict_data, now, operator, dict_data.c.id.in_(list(ids))))
