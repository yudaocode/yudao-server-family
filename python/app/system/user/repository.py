"""system_users 的查询（带 tenant_id）。登录与令牌签发在没有登录用户的上下文里执行（Java 数据权限不生效），
只按租户过滤；管理接口的读写（`scoped_*`）另加部门数据权限条件（DataScope.users：dept_id 与本人 id）。

逻辑删除：deleteById 补 updater、update_time（与 python/AGENTS.md 的删除填充规则一致）。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast

from sqlalchemy import ColumnElement, CursorResult, RowMapping, Select, func, insert, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.pojo import PageParam, PageResult
from app.framework.datapermission import DataScope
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
from app.framework.tenant import TenantScope
from app.framework.web.params import TimeRange
from app.system.models.tables import users


async def select_by_username(session: AsyncSession, scope: TenantScope, username: str) -> list[RowMapping]:
    """AdminUserMapper#selectByUsername（selectOne：取两行，多于一行由 service 报错）。"""
    stmt = (
        select(users)
        .where(scope.where(users), not_deleted(users), users.c.username == username)
        .order_by(users.c.id)
        .limit(2)
    )
    return list((await session.execute(stmt)).mappings())


async def select_by_mobile(session: AsyncSession, scope: TenantScope, mobile: str) -> list[RowMapping]:
    """AdminUserMapper#selectByMobile（selectOne：取两行，多于一行由 service 报错）。"""
    stmt = (
        select(users)
        .where(scope.where(users), not_deleted(users), users.c.mobile == mobile)
        .order_by(users.c.id)
        .limit(2)
    )
    return list((await session.execute(stmt)).mappings())


async def select_by_id(session: AsyncSession, scope: TenantScope, user_id: int) -> RowMapping | None:
    stmt = select(users).where(scope.where(users), not_deleted(users), users.c.id == user_id).limit(1)
    return (await session.execute(stmt)).mappings().first()


async def lock_for_token(session: AsyncSession, scope: TenantScope, user_id: int) -> RowMapping | None:
    """签发令牌前在调用方事务里对用户行加共享锁，与禁用、删除用户的写锁串行。"""
    stmt = (
        select(users)
        .where(scope.where(users), not_deleted(users), users.c.id == user_id)
        .limit(1)
        .with_for_update(read=True)
    )
    return (await session.execute(stmt)).mappings().first()


async def update_login(
    session: AsyncSession, scope: TenantScope, user_id: int, ip: str, now: datetime, operator: int | None
) -> None:
    """AdminUserServiceImpl#updateUserLogin（updateById）：写 login_ip、login_date 与填充列 update_time、updater
    （匿名登录时 updater 为 NULL）。"""
    values: dict[str, object] = {"login_ip": ip, "login_date": now, "update_time": now}
    values["updater"] = str(operator) if operator is not None else None
    await session.execute(
        update(users).where(scope.where(users), not_deleted(users), users.c.id == user_id).values(values)
    )


# ---------- 管理接口：租户 + 部门数据权限 ----------


def _scoped(scope: TenantScope, data: DataScope) -> list[ColumnElement[bool]]:
    return [scope.where(users), not_deleted(users), data.users(users)]


def _scoped_select(scope: TenantScope, data: DataScope, *conditions: ColumnElement[bool]) -> Select[Any]:
    return select(users).where(*_scoped(scope, data), *conditions)


async def scoped_first(
    session: AsyncSession, scope: TenantScope, data: DataScope, *conditions: ColumnElement[bool]
) -> RowMapping | None:
    """selectById、selectByMobile、selectByEmail 等（selectOne：多于一行按系统异常）。"""
    return await one_mapping(session, _scoped_select(scope, data, *conditions).order_by(users.c.id))


async def scoped_lock(session: AsyncSession, scope: TenantScope, data: DataScope, user_id: int) -> bool:
    """在事务里对数据权限、租户范围内的用户行加排他锁，返回是否匹配到行（Java updateById 的 matched rows）。"""
    stmt = _scoped_select(scope, data, users.c.id == user_id).limit(1).with_for_update()
    return await first_mapping(session, stmt) is not None


async def scoped_count(session: AsyncSession, scope: TenantScope, data: DataScope) -> int:
    stmt = select(func.count()).select_from(users).where(*_scoped(scope, data))
    return int((await session.execute(stmt)).scalar_one())


async def insert_user(
    session: AsyncSession, scope: TenantScope, values: dict[str, Any], now: datetime, operator: int | None
) -> int:
    row = {**values, "tenant_id": scope.insert_id(), **audit_values(now, operator, insert=True)}
    # AdminUserServiceImpl#createUser 有 @Transactional：负数编号回填越界时整体回滚
    return await insert_returning_id(session, insert(users).values(row), rollback_on_key_overflow=True)


async def scoped_update(
    session: AsyncSession,
    scope: TenantScope,
    data: DataScope,
    user_id: int,
    values: dict[str, Any],
    now: datetime,
    operator: int | None,
) -> None:
    """updateById：范围外的用户匹配不到行，不报错。"""
    stmt = (
        update(users)
        .where(*_scoped(scope, data), users.c.id == user_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def scoped_delete(
    session: AsyncSession, scope: TenantScope, data: DataScope, user_id: int, now: datetime, operator: int | None
) -> bool:
    """deleteById，返回是否删除了行。"""
    stmt = mark_deleted_by(users, now, operator, scope.where(users), data.users(users), users.c.id == user_id)
    result = cast(CursorResult[Any], await session.execute(stmt))
    return bool(result.rowcount)


async def scoped_page(
    session: AsyncSession,
    scope: TenantScope,
    data: DataScope,
    page: PageParam,
    *,
    username: str | None,
    mobile: str | None,
    status: int | None,
    create_time: TimeRange,
    dept_ids: Sequence[int] | None,
    user_ids: Sequence[int] | None,
) -> PageResult[RowMapping]:
    """AdminUserMapper#selectPage：likeIfPresent username、mobile，eqIfPresent status，betweenIfPresent createTime，
    inIfPresent deptId、id，按 id 倒序。"""
    stmt = _scoped_select(
        scope,
        data,
        like_if_present(users.c.username, username),
        like_if_present(users.c.mobile, mobile),
        eq_if_present(users.c.status, status),
        between_if_present(users.c.create_time, *create_time),
        users.c.dept_id.in_(list(dept_ids)) if dept_ids else true(),
        users.c.id.in_(list(user_ids)) if user_ids else true(),
    )
    return await paginate(session, stmt, [users.c.id.desc()], page)


async def scoped_list(
    session: AsyncSession, scope: TenantScope, data: DataScope, *conditions: ColumnElement[bool]
) -> list[RowMapping]:
    stmt = _scoped_select(scope, data, *conditions).order_by(users.c.id)
    return list((await session.execute(stmt)).mappings())
