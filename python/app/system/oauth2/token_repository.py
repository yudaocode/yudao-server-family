"""访问令牌与刷新令牌的查询与写入。两张表都带 tenant_id；按令牌值全局识别时用 `GLOBAL_LOOKUP`，依据是 Java
OAuth2AccessTokenMapper#selectByAccessToken、OAuth2RefreshTokenMapper#selectByRefreshToken 标注 @TenantIgnore。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import RowMapping, insert, select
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
    paginate,
)
from app.framework.tenant import TenantScope
from app.system.models.tables import oauth2_access_token as access_table
from app.system.models.tables import oauth2_code as code_table
from app.system.models.tables import oauth2_refresh_token as refresh_table


@dataclass(frozen=True, slots=True)
class AccessTokenPageFilter:
    """OAuth2AccessTokenPageReqVO 的筛选条件，None 为不筛选。"""

    user_id: int | None = None
    user_type: int | None = None
    client_id: str | None = None


GLOBAL_LOOKUP = TenantScope.ignore("按令牌值全局识别：Java selectByAccessToken/selectByRefreshToken 标注 @TenantIgnore")


async def select_refresh_token(
    session: AsyncSession, scope: TenantScope, token: str, *, lock: bool = False
) -> RowMapping | None:
    """按刷新令牌值查找；lock 时加排他锁。"""
    stmt = (
        select(refresh_table)
        .where(scope.where(refresh_table), not_deleted(refresh_table), refresh_table.c.refresh_token == token)
        .order_by(refresh_table.c.id)
        .limit(1)
    )
    if lock:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).mappings().first()


async def select_access_token(session: AsyncSession, scope: TenantScope, token: str) -> RowMapping | None:
    stmt = (
        select(access_table)
        .where(scope.where(access_table), not_deleted(access_table), access_table.c.access_token == token)
        .order_by(access_table.c.id)
        .limit(1)
    )
    return (await session.execute(stmt)).mappings().first()


async def select_access_tokens_by_refresh_token_for_update(
    session: AsyncSession, scope: TenantScope, refresh_token: str
) -> list[RowMapping]:
    """加锁读取同一刷新令牌下的访问令牌（当前读，能看到刚提交的令牌）。"""
    stmt = (
        select(access_table)
        .where(scope.where(access_table), not_deleted(access_table), access_table.c.refresh_token == refresh_token)
        .order_by(access_table.c.id)
        .with_for_update()
    )
    return list((await session.execute(stmt)).mappings())


async def exists_access_token(session: AsyncSession, scope: TenantScope, token_id: int) -> bool:
    stmt = (
        select(access_table.c.id)
        .where(scope.where(access_table), not_deleted(access_table), access_table.c.id == token_id)
        .limit(1)
    )
    return (await session.execute(stmt)).first() is not None


async def insert_refresh_token(
    session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None
) -> int:
    """插入刷新令牌，返回主键。operator 为本次请求的登录用户（写 creator、updater），匿名时两列取默认值。"""
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(refresh_table).values(row))


async def insert_access_token(
    session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None
) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(access_table).values(row))


async def delete_access_token_by_id(
    session: AsyncSession, scope: TenantScope, token_id: int, now: datetime, operator: int | None
) -> bool:
    """逻辑删除一条访问令牌（Java deleteById，填充 update_time 与 updater），返回是否由本次删除。"""
    result = await session.execute(
        mark_deleted_by(access_table, now, operator, scope.where(access_table), access_table.c.id == token_id)
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def delete_codes_by_users(
    session: AsyncSession,
    scope: TenantScope,
    user_ids: Sequence[int],
    user_type: int,
    now: datetime,
    operator: int | None,
) -> None:
    """逻辑删除这些用户未删除的授权码（Java 先查再 deleteByIds，填充 update_time 与 updater）。"""
    stmt = mark_deleted_by(
        code_table,
        now,
        operator,
        scope.where(code_table),
        code_table.c.user_id.in_(list(user_ids)),
        code_table.c.user_type == user_type,
    )
    await session.execute(stmt)


async def select_refresh_tokens_by_users(
    session: AsyncSession, scope: TenantScope, user_ids: Sequence[int], user_type: int
) -> list[RowMapping]:
    stmt = (
        select(refresh_table)
        .where(
            scope.where(refresh_table),
            not_deleted(refresh_table),
            refresh_table.c.user_id.in_(list(user_ids)),
            refresh_table.c.user_type == user_type,
        )
        .order_by(refresh_table.c.id)
    )
    return list((await session.execute(stmt)).mappings())


async def lock_refresh_tokens_by_ids(session: AsyncSession, scope: TenantScope, ids: Sequence[int]) -> list[RowMapping]:
    """按主键加排他锁读取刷新令牌（当前读，排除已被并发删除的行）。"""
    stmt = (
        select(refresh_table)
        .where(scope.where(refresh_table), not_deleted(refresh_table), refresh_table.c.id.in_(list(ids)))
        .order_by(refresh_table.c.id)
        .with_for_update()
    )
    return list((await session.execute(stmt)).mappings())


async def select_access_tokens_by_users(
    session: AsyncSession, scope: TenantScope, user_ids: Sequence[int], user_type: int
) -> list[RowMapping]:
    stmt = (
        select(access_table)
        .where(
            scope.where(access_table),
            not_deleted(access_table),
            access_table.c.user_id.in_(list(user_ids)),
            access_table.c.user_type == user_type,
        )
        .order_by(access_table.c.id)
    )
    return list((await session.execute(stmt)).mappings())


async def delete_refresh_tokens_by_ids(
    session: AsyncSession, scope: TenantScope, ids: Sequence[int], now: datetime, operator: int | None
) -> bool:
    """逻辑删除刷新令牌（Java deleteById、deleteByIds，填充 update_time 与 updater），返回是否有行由本次删除。"""
    result = await session.execute(
        mark_deleted_by(refresh_table, now, operator, scope.where(refresh_table), refresh_table.c.id.in_(list(ids)))
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def delete_refresh_token(session: AsyncSession, scope: TenantScope, token: str) -> bool:
    """按令牌值逻辑删除刷新令牌（Java deleteByRefreshToken 是 delete(Wrapper)，不填充审计列），返回是否由本次删除。"""
    result = await session.execute(
        mark_deleted(refresh_table, scope.where(refresh_table), refresh_table.c.refresh_token == token)
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def select_access_token_page(
    session: AsyncSession,
    scope: TenantScope,
    page: PageParam,
    filters: AccessTokenPageFilter,
    now: datetime,
) -> PageResult[RowMapping]:
    """OAuth2AccessTokenMapper#selectPage：请求租户内 user_id、user_type 精确，client_id 模糊，只取未过期的
    （expires_time 晚于当前时间），按 id 倒序。"""
    stmt = select(access_table).where(
        scope.where(access_table),
        not_deleted(access_table),
        eq_if_present(access_table.c.user_id, filters.user_id),
        eq_if_present(access_table.c.user_type, filters.user_type),
        like_if_present(access_table.c.client_id, filters.client_id),
        access_table.c.expires_time > now,
    )
    return await paginate(session, stmt, [access_table.c.id.desc()], page)
