"""system_post 的读写（带 tenant_id）。"""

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
    insert_returning_id,
    like_if_present,
    mark_deleted,
    mark_deleted_by,
    not_deleted,
    one_mapping,
    paginate,
)
from app.framework.tenant import TenantScope
from app.system.models.tables import post, user_post


def _select(scope: TenantScope, *conditions: ColumnElement[bool]) -> Select[Any]:
    return select(post).where(scope.where(post), not_deleted(post), *conditions)


async def select_one(session: AsyncSession, scope: TenantScope, *conditions: ColumnElement[bool]) -> RowMapping | None:
    """selectById、selectByName、selectByCode（selectOne：多于一行按系统异常）。"""
    return await one_mapping(session, _select(scope, *conditions).order_by(post.c.id))


async def select_by_ids(session: AsyncSession, scope: TenantScope, ids: Sequence[int]) -> list[RowMapping]:
    if not ids:
        return []
    stmt = _select(scope, post.c.id.in_(list(ids))).order_by(post.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_list_by_status(session: AsyncSession, scope: TenantScope, status: int) -> list[RowMapping]:
    stmt = _select(scope, post.c.status == status).order_by(post.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_page(
    session: AsyncSession, scope: TenantScope, page: PageParam, code: str | None, name: str | None, status: int | None
) -> PageResult[RowMapping]:
    """PostMapper#selectPage：likeIfPresent code、name，eqIfPresent status，按 id 倒序。"""
    stmt = _select(
        scope,
        like_if_present(post.c.code, code),
        like_if_present(post.c.name, name),
        eq_if_present(post.c.status, status),
    )
    return await paginate(session, stmt, [post.c.id.desc()], page)


async def insert_post(
    session: AsyncSession, scope: TenantScope, values: dict[str, Any], now: datetime, operator: int | None
) -> int:
    row = {**values, "tenant_id": scope.insert_id(), **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(post).values(row))


async def update_by_id(
    session: AsyncSession, scope: TenantScope, post_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    stmt = (
        update(post)
        .where(scope.where(post), not_deleted(post), post.c.id == post_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_by_ids(
    session: AsyncSession, scope: TenantScope, ids: Sequence[int], now: datetime, operator: int | None
) -> None:
    if not ids:
        return
    await session.execute(mark_deleted_by(post, now, operator, scope.where(post), post.c.id.in_(list(ids))))


async def select_user_post_ids(session: AsyncSession, scope: TenantScope, user_id: int) -> list[int]:
    """UserPostMapper#selectListByUserId 的岗位编号（按主键顺序）。"""
    stmt = (
        select(user_post.c.post_id)
        .where(scope.where(user_post), not_deleted(user_post), user_post.c.user_id == user_id)
        .order_by(user_post.c.id)
    )
    return [int(value) for value in (await session.execute(stmt)).scalars()]


async def insert_user_posts(
    session: AsyncSession,
    scope: TenantScope,
    user_id: int,
    post_ids: Sequence[int],
    now: datetime,
    operator: int | None,
) -> None:
    """UserPostMapper#insertBatch：逐行插入。"""
    tenant_id = scope.insert_id()
    for post_id in post_ids:
        row = {
            "user_id": user_id,
            "post_id": post_id,
            "tenant_id": tenant_id,
            **audit_values(now, operator, insert=True),
        }
        await insert_returning_id(session, insert(user_post).values(row))


async def delete_user_posts(
    session: AsyncSession, scope: TenantScope, user_id: int, post_ids: Sequence[int] | None
) -> None:
    """UserPostMapper#deleteByUserIdAndPostId；post_ids 为 None 时按 deleteByUserId 删除全部。delete(Wrapper) 只改
    deleted 列。"""
    conditions = [scope.where(user_post), user_post.c.user_id == user_id]
    if post_ids is not None:
        if not post_ids:
            return
        conditions.append(user_post.c.post_id.in_(list(post_ids)))
    await session.execute(mark_deleted(user_post, *conditions))
