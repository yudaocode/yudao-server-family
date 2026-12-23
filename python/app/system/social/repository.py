"""system_social_client、system_social_user、system_social_user_bind 的读写。三张表都继承 BaseDO 而未标 @TenantIgnore，
按租户隔离。"""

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
    mark_deleted,
    mark_deleted_by,
    not_deleted,
    one_mapping,
    paginate,
)
from app.framework.tenant import TenantScope
from app.system.models.tables import social_client as client_table
from app.system.models.tables import social_user as user_table
from app.system.models.tables import social_user_bind as bind_table
from app.system.models.tables import users as users_table


def _clients(scope: TenantScope, *conditions: ColumnElement[bool]) -> Select[Any]:
    return select(client_table).where(scope.where(client_table), not_deleted(client_table), *conditions)


def _users(scope: TenantScope, *conditions: ColumnElement[bool]) -> Select[Any]:
    return select(user_table).where(scope.where(user_table), not_deleted(user_table), *conditions)


# ========== 社交客户端 ==========


async def select_client(session: AsyncSession, scope: TenantScope, client_id: int) -> RowMapping | None:
    return await first_mapping(session, _clients(scope, client_table.c.id == client_id).limit(1))


async def select_client_by_type(
    session: AsyncSession, scope: TenantScope, social_type: int, user_type: int
) -> RowMapping | None:
    """SocialClientMapper#selectBySocialTypeAndUserType（selectOne）：多于一行按系统异常。"""
    return await one_mapping(
        session, _clients(scope, client_table.c.social_type == social_type, client_table.c.user_type == user_type)
    )


async def select_client_page(
    session: AsyncSession,
    scope: TenantScope,
    page: PageParam,
    filters: dict[str, Any],
) -> PageResult[RowMapping]:
    """SocialClientMapper#selectPage：name、clientId 模糊，socialType、userType、status 精确，按 id 倒序。"""
    stmt = _clients(
        scope,
        like_if_present(client_table.c.name, filters.get("name")),
        eq_if_present(client_table.c.social_type, filters.get("social_type")),
        eq_if_present(client_table.c.user_type, filters.get("user_type")),
        like_if_present(client_table.c.client_id, filters.get("client_id")),
        eq_if_present(client_table.c.status, filters.get("status")),
    )
    return await paginate(session, stmt, [client_table.c.id.desc()], page)


async def insert_client(
    session: AsyncSession, scope: TenantScope, values: dict[str, Any], now: datetime, operator: int | None
) -> int:
    row = {**values, "tenant_id": scope.insert_id(), **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(client_table).values(row))


async def update_client(
    session: AsyncSession,
    scope: TenantScope,
    client_id: int,
    values: dict[str, Any],
    now: datetime,
    operator: int | None,
) -> None:
    stmt = (
        update(client_table)
        .where(scope.where(client_table), not_deleted(client_table), client_table.c.id == client_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_clients(
    session: AsyncSession, scope: TenantScope, ids: Sequence[int], now: datetime, operator: int | None
) -> None:
    if not ids:
        return
    await session.execute(
        mark_deleted_by(client_table, now, operator, scope.where(client_table), client_table.c.id.in_(list(ids)))
    )


# ========== 社交用户 ==========


async def select_user(
    session: AsyncSession, scope: TenantScope, social_user_id: int, *, lock: bool = False
) -> RowMapping | None:
    stmt = _users(scope, user_table.c.id == social_user_id)
    if lock:
        stmt = stmt.with_for_update()
    return await first_mapping(session, stmt)


async def select_user_by_type_and_openid(
    session: AsyncSession, scope: TenantScope, social_type: int, openid: str
) -> RowMapping | None:
    """SocialUserMapper#selectByTypeAndOpenid（selectFirstOne）：多于一行时取编号最小的一行，不报错（Java 没有指定
    排序）。"""
    stmt = _users(scope, user_table.c.type == social_type, user_table.c.openid == openid).order_by(user_table.c.id)
    return await first_mapping(session, stmt.limit(1))


async def select_users_by_ids(session: AsyncSession, scope: TenantScope, ids: Sequence[int]) -> list[RowMapping]:
    if not ids:
        return []
    stmt = _users(scope, user_table.c.id.in_(list(ids))).order_by(user_table.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_user_page(
    session: AsyncSession,
    scope: TenantScope,
    page: PageParam,
    social_type: int | None,
    nickname: str | None,
    openid: str | None,
    create_time: tuple[datetime | None, datetime | None],
) -> PageResult[RowMapping]:
    """SocialUserMapper#selectPage：type 精确，nickname、openid 模糊，createTime 区间，按 id 倒序。"""
    stmt = _users(
        scope,
        eq_if_present(user_table.c.type, social_type),
        like_if_present(user_table.c.nickname, nickname),
        like_if_present(user_table.c.openid, openid),
        between_if_present(user_table.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [user_table.c.id.desc()], page)


async def insert_user(
    session: AsyncSession, scope: TenantScope, values: dict[str, Any], now: datetime, operator: int | None
) -> int:
    row = {**values, "tenant_id": scope.insert_id(), **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(user_table).values(row))


async def update_user(
    session: AsyncSession,
    scope: TenantScope,
    social_user_id: int,
    values: dict[str, Any],
    now: datetime,
    operator: int | None,
) -> None:
    stmt = (
        update(user_table)
        .where(scope.where(user_table), not_deleted(user_table), user_table.c.id == social_user_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


# ========== 社交绑定 ==========


async def select_bind(
    session: AsyncSession, scope: TenantScope, user_type: int, social_user_id: int
) -> RowMapping | None:
    """SocialUserBindMapper#selectByUserTypeAndSocialUserId（selectOne）：多于一行按系统异常。"""
    stmt = select(bind_table).where(
        scope.where(bind_table),
        not_deleted(bind_table),
        bind_table.c.user_type == user_type,
        bind_table.c.social_user_id == social_user_id,
    )
    return await one_mapping(session, stmt)


async def select_bound_social_user_ids(
    session: AsyncSession, scope: TenantScope, user_id: int, user_type: int
) -> list[int]:
    stmt = select(bind_table.c.social_user_id).where(
        scope.where(bind_table),
        not_deleted(bind_table),
        bind_table.c.user_id == user_id,
        bind_table.c.user_type == user_type,
    )
    return [int(row[0]) for row in await session.execute(stmt)]


async def delete_binds(session: AsyncSession, scope: TenantScope, *conditions: ColumnElement[bool]) -> None:
    """SocialUserBindMapper 的 delete：逻辑删除（同 Java 的 delete，不写删除人）。"""
    await session.execute(mark_deleted(bind_table, scope.where(bind_table), *conditions))


async def insert_bind(
    session: AsyncSession, scope: TenantScope, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    row = {**values, "tenant_id": scope.insert_id(), **audit_values(now, operator, insert=True)}
    await insert_returning_id(session, insert(bind_table).values(row))


async def lock_user(session: AsyncSession, scope: TenantScope, user_id: int) -> RowMapping | None:
    """绑定前锁定被绑定的管理员（本租户、未删除）。"""
    stmt = (
        select(users_table.c.id, users_table.c.nickname, users_table.c.status)
        .where(scope.where(users_table), not_deleted(users_table), users_table.c.id == user_id)
        .with_for_update()
    )
    return await first_mapping(session, stmt)
