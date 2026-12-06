"""system_dept 的读写：带 tenant_id，并受部门数据权限（id 列）约束，查询、计数、更新与删除都加两种条件。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, RowMapping, Select, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.datapermission import DataScope
from app.framework.db import (
    audit_values,
    eq_if_present,
    first_mapping,
    insert_returning_id,
    like_if_present,
    mark_deleted_by,
    not_deleted,
    one_mapping,
)
from app.framework.tenant import TenantScope
from app.system.models.tables import dept


def _where(scope: TenantScope, data: DataScope) -> list[ColumnElement[bool]]:
    return [scope.where(dept), not_deleted(dept), data.dept(dept)]


def _select(scope: TenantScope, data: DataScope, *conditions: ColumnElement[bool]) -> Select[Any]:
    return select(dept).where(*_where(scope, data), *conditions)


async def select_by_id(session: AsyncSession, scope: TenantScope, data: DataScope, dept_id: int) -> RowMapping | None:
    stmt = _select(scope, data, dept.c.id == dept_id).limit(1)
    return await first_mapping(session, stmt)


async def select_by_ids(
    session: AsyncSession, scope: TenantScope, data: DataScope, ids: Sequence[int]
) -> list[RowMapping]:
    if not ids:
        return []
    stmt = _select(scope, data, dept.c.id.in_(list(ids))).order_by(dept.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_list(
    session: AsyncSession, scope: TenantScope, data: DataScope, name: str | None, status: int | None
) -> list[RowMapping]:
    """DeptMapper#selectList(DeptListReqVO)：MyBatis 不排序，按主键取出后由 service 按 sort 稳定排序。"""
    stmt = _select(scope, data, like_if_present(dept.c.name, name), eq_if_present(dept.c.status, status))
    return list((await session.execute(stmt.order_by(dept.c.id))).mappings())


async def select_by_parent_id_and_name(
    session: AsyncSession, scope: TenantScope, data: DataScope, parent_id: int, name: str
) -> RowMapping | None:
    """DeptMapper#selectByParentIdAndName（selectOne：多于一行按系统异常）。"""
    stmt = _select(scope, data, dept.c.parent_id == parent_id, dept.c.name == name).order_by(dept.c.id)
    return await one_mapping(session, stmt)


async def select_count_by_parent_id(session: AsyncSession, scope: TenantScope, data: DataScope, parent_id: int) -> int:
    stmt = select(func.count()).select_from(dept).where(*_where(scope, data), dept.c.parent_id == parent_id)
    return int((await session.execute(stmt)).scalar_one())


async def select_list_by_parent_ids(
    session: AsyncSession, scope: TenantScope, data: DataScope, parent_ids: Sequence[int]
) -> list[RowMapping]:
    if not parent_ids:
        return []
    stmt = _select(scope, data, dept.c.parent_id.in_(list(parent_ids))).order_by(dept.c.id)
    return list((await session.execute(stmt)).mappings())


async def insert_dept(
    session: AsyncSession, scope: TenantScope, values: dict[str, Any], now: datetime, operator: int | None
) -> int:
    row = {**values, "tenant_id": scope.insert_id(), **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(dept).values(row))


async def update_by_id(
    session: AsyncSession,
    scope: TenantScope,
    data: DataScope,
    dept_id: int,
    values: dict[str, Any],
    now: datetime,
    operator: int | None,
) -> None:
    stmt = (
        update(dept)
        .where(*_where(scope, data), dept.c.id == dept_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_by_ids(
    session: AsyncSession, scope: TenantScope, data: DataScope, ids: Sequence[int], now: datetime, operator: int | None
) -> None:
    if not ids:
        return
    await session.execute(
        mark_deleted_by(dept, now, operator, scope.where(dept), data.dept(dept), dept.c.id.in_(list(ids)))
    )
