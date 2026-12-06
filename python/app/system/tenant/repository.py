"""system_tenant 的查询。TenantDO 是 @TenantIgnore 的表（没有 tenant_id 列），查询不加租户条件。"""

from __future__ import annotations

from sqlalchemy import RowMapping, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.db import not_deleted
from app.system.models.tables import tenant


async def select_by_name(session: AsyncSession, name: str) -> list[RowMapping]:
    """TenantMapper#selectByName（selectOne：取两行，多于一行由 service 报错）。"""
    stmt = select(tenant).where(not_deleted(tenant), tenant.c.name == name).order_by(tenant.c.id).limit(2)
    return list((await session.execute(stmt)).mappings())


async def select_by_id(session: AsyncSession, tenant_id: int) -> RowMapping | None:
    """TenantMapper#selectById。"""
    stmt = select(tenant).where(not_deleted(tenant), tenant.c.id == tenant_id).limit(1)
    return (await session.execute(stmt)).mappings().first()


async def select_list_by_status(session: AsyncSession, status: int) -> list[RowMapping]:
    """TenantMapper#selectListByStatus。"""
    stmt = select(tenant).where(not_deleted(tenant), tenant.c.status == status).order_by(tenant.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_list_by_website(session: AsyncSession, website: str) -> list[RowMapping]:
    """TenantMapper#selectListByWebsite：MyBatisUtils.findInSet("websites") 的 MySQL 形式。"""
    stmt = (
        select(tenant)
        .where(not_deleted(tenant), func.find_in_set(website, tenant.c.websites) > 0)
        .order_by(tenant.c.id)
    )
    return list((await session.execute(stmt)).mappings())
