"""system_users 的查询（带 tenant_id）。登录与令牌签发在没有登录用户的上下文里执行（Java 数据权限不生效），
这里只按租户过滤；带数据范围的管理接口在后续阶段加入。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import RowMapping, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.db import not_deleted
from app.framework.tenant import TenantScope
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
    """AdminUserServiceImpl#updateUserLogin：显式写 login_ip、login_date、update_time；有登录用户时写 updater。"""
    values: dict[str, object] = {"login_ip": ip, "login_date": now, "update_time": now}
    if operator is not None:
        values["updater"] = str(operator)
    await session.execute(
        update(users).where(scope.where(users), not_deleted(users), users.c.id == user_id).values(values)
    )
