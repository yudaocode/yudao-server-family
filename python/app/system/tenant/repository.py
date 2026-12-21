"""system_tenant、system_tenant_package 的读写。TenantDO、TenantPackageDO 是 @TenantIgnore 的表（没有 tenant_id
列），查询不加租户条件。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import RowMapping, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import (
    audit_values,
    between_if_present,
    eq_if_present,
    find_in_set,
    first_mapping,
    insert_returning_id,
    like_if_present,
    mark_deleted_by,
    not_deleted,
    one_mapping,
    paginate,
)
from app.framework.web.params import TimeRange
from app.system.models.tables import tenant, tenant_package

# 行锁：None 不加锁，"share" 为 FOR SHARE，"update" 为 FOR UPDATE
Lock = Literal["share", "update"] | None


async def select_by_name(session: AsyncSession, name: str) -> list[RowMapping]:
    """TenantMapper#selectByName（selectOne：取两行，多于一行由 service 报错）。"""
    stmt = select(tenant).where(not_deleted(tenant), tenant.c.name == name).order_by(tenant.c.id).limit(2)
    return list((await session.execute(stmt)).mappings())


async def select_by_id(session: AsyncSession, tenant_id: int, *, lock: Lock = None) -> RowMapping | None:
    """TenantMapper#selectById；lock 时在调用方事务里加行锁。"""
    stmt = select(tenant).where(not_deleted(tenant), tenant.c.id == tenant_id).limit(1)
    if lock is not None:
        stmt = stmt.with_for_update(read=lock == "share")
    return await first_mapping(session, stmt)


async def select_list_by_status(session: AsyncSession, status: int) -> list[RowMapping]:
    """TenantMapper#selectListByStatus。"""
    stmt = select(tenant).where(not_deleted(tenant), tenant.c.status == status).order_by(tenant.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_list_by_website(session: AsyncSession, website: str) -> list[RowMapping]:
    """TenantMapper#selectListByWebsite：MyBatisUtils.findInSet("websites")（按方言，见 db.find_in_set）。"""
    stmt = select(tenant).where(not_deleted(tenant), find_in_set(website, tenant.c.websites)).order_by(tenant.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_list_by_package(session: AsyncSession, package_id: int) -> list[RowMapping]:
    """TenantMapper#selectListByPackageId：按主键升序。"""
    stmt = select(tenant).where(not_deleted(tenant), tenant.c.package_id == package_id).order_by(tenant.c.id)
    return list((await session.execute(stmt)).mappings())


async def count_by_package(session: AsyncSession, package_id: int) -> int:
    """TenantMapper#selectCountByPackageId。"""
    stmt = select(func.count()).select_from(tenant).where(not_deleted(tenant), tenant.c.package_id == package_id)
    return int((await session.execute(stmt)).scalar_one())


async def select_page(
    session: AsyncSession,
    page: PageParam,
    *,
    name: str | None,
    contact_name: str | None,
    contact_mobile: str | None,
    status: int | None,
    create_time: TimeRange,
) -> PageResult[RowMapping]:
    """TenantMapper#selectPage：likeIfPresent name、contactName、contactMobile，eqIfPresent status，
    betweenIfPresent createTime，id 倒序。"""
    stmt = select(tenant).where(
        not_deleted(tenant),
        like_if_present(tenant.c.name, name),
        like_if_present(tenant.c.contact_name, contact_name),
        like_if_present(tenant.c.contact_mobile, contact_mobile),
        eq_if_present(tenant.c.status, status),
        between_if_present(tenant.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [tenant.c.id.desc()], page)


async def insert_tenant(session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    # TenantServiceImpl#createTenant 有 @DSTransactional：负数编号回填越界时整体回滚
    return await insert_returning_id(session, insert(tenant).values(row), rollback_on_key_overflow=True)


async def update_tenant(
    session: AsyncSession, tenant_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    """TenantMapper#updateById：只写给出的列，并补 updater、update_time。"""
    stmt = (
        update(tenant)
        .where(not_deleted(tenant), tenant.c.id == tenant_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_tenants(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    """TenantMapper#deleteById、deleteByIds：逻辑删除并补 updater、update_time（TenantDO 继承 BaseDO）。"""
    if ids:
        await session.execute(mark_deleted_by(tenant, now, operator, tenant.c.id.in_(list(ids))))


# ---------- 租户套餐 ----------


async def select_package(session: AsyncSession, package_id: int, *, lock: Lock = None) -> RowMapping | None:
    """TenantPackageMapper#selectById；lock 时在调用方事务里加行锁。"""
    stmt = select(tenant_package).where(not_deleted(tenant_package), tenant_package.c.id == package_id).limit(1)
    if lock is not None:
        stmt = stmt.with_for_update(read=lock == "share")
    return await first_mapping(session, stmt)


async def select_package_by_name(session: AsyncSession, name: str) -> RowMapping | None:
    """TenantPackageMapper#selectByName（selectOne：多于一行按系统异常）。"""
    stmt = select(tenant_package).where(not_deleted(tenant_package), tenant_package.c.name == name)
    return await one_mapping(session, stmt.order_by(tenant_package.c.id))


async def select_package_page(
    session: AsyncSession,
    page: PageParam,
    *,
    name: str | None,
    status: int | None,
    remark: str | None,
    create_time: TimeRange,
) -> PageResult[RowMapping]:
    """TenantPackageMapper#selectPage：likeIfPresent name、remark，eqIfPresent status，betweenIfPresent createTime，
    id 倒序。"""
    stmt = select(tenant_package).where(
        not_deleted(tenant_package),
        like_if_present(tenant_package.c.name, name),
        eq_if_present(tenant_package.c.status, status),
        like_if_present(tenant_package.c.remark, remark),
        between_if_present(tenant_package.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [tenant_package.c.id.desc()], page)


async def select_packages_by_status(session: AsyncSession, status: int) -> list[RowMapping]:
    """TenantPackageMapper#selectListByStatus。"""
    stmt = (
        select(tenant_package)
        .where(not_deleted(tenant_package), tenant_package.c.status == status)
        .order_by(tenant_package.c.id)
    )
    return list((await session.execute(stmt)).mappings())


async def insert_package(session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(tenant_package).values(row))


async def update_package(
    session: AsyncSession, package_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    stmt = (
        update(tenant_package)
        .where(not_deleted(tenant_package), tenant_package.c.id == package_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def lock_packages_for_delete(session: AsyncSession, ids: Sequence[int | None]) -> None:
    """删除前按编号升序对套餐行加排他锁（FOR UPDATE，家族补充，Java 没有）；None 成员与已删除、不存在的编号锁不到行。"""
    present = sorted({package_id for package_id in ids if package_id is not None})
    if present:
        stmt = (
            select(tenant_package.c.id)
            .where(not_deleted(tenant_package), tenant_package.c.id.in_(present))
            .order_by(tenant_package.c.id)
            .with_for_update()
        )
        await session.execute(stmt)


async def delete_packages(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    """TenantPackageMapper#deleteById、deleteByIds：逻辑删除并补 updater、update_time。"""
    if ids:
        await session.execute(mark_deleted_by(tenant_package, now, operator, tenant_package.c.id.in_(list(ids))))
