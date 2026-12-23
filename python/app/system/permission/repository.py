"""角色、菜单与授权的读写。system_user_role、system_role、system_role_menu 带租户；system_menu、system_tenant、
system_tenant_package 是 @TenantIgnore 的实体，没有 tenant_id 列。

逻辑删除：按主键删除（deleteById、deleteByIds）补 updater、update_time；按条件删除（delete(Wrapper)，如
deleteListByRoleId）只改 deleted 列（MyBatis-Plus 3.5.18 逻辑删除的 Delete 方法没有实体可填充）。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, RowMapping, Select, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import (
    audit_values,
    between_if_present,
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
from app.framework.web.params import TimeRange
from app.system.models.tables import menu, role, role_menu, tenant, tenant_package, user_role

_IN_BATCH = 1000


async def select_user_role_ids(session: AsyncSession, scope: TenantScope, user_id: int) -> list[int]:
    """UserRoleMapper#selectListByUserId。"""
    stmt = (
        select(user_role.c.role_id)
        .where(scope.where(user_role), not_deleted(user_role), user_role.c.user_id == user_id)
        .order_by(user_role.c.id)
    )
    return list((await session.execute(stmt)).scalars())


async def select_user_ids_by_role_id(session: AsyncSession, scope: TenantScope, role_id: int) -> list[int]:
    """UserRoleMapper#selectListByRoleIds 的用户编号（按主键顺序）。"""
    stmt = (
        select(user_role.c.user_id)
        .where(scope.where(user_role), not_deleted(user_role), user_role.c.role_id == role_id)
        .order_by(user_role.c.id)
    )
    return list((await session.execute(stmt)).scalars())


async def select_roles_by_ids(session: AsyncSession, scope: TenantScope, ids: Sequence[int]) -> list[RowMapping]:
    """RoleMapper#selectByIds。"""
    if not ids:
        return []
    stmt = select(role).where(scope.where(role), not_deleted(role), role.c.id.in_(list(ids))).order_by(role.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_menu_ids_by_role_ids(session: AsyncSession, scope: TenantScope, role_ids: Sequence[int]) -> list[int]:
    """RoleMenuMapper#selectListByRoleId。"""
    if not role_ids:
        return []
    stmt = (
        select(role_menu.c.menu_id)
        .where(scope.where(role_menu), not_deleted(role_menu), role_menu.c.role_id.in_(list(role_ids)))
        .order_by(role_menu.c.id)
    )
    return list((await session.execute(stmt)).scalars())


async def exists_role_menu(
    session: AsyncSession, scope: TenantScope, role_ids: Sequence[int], menu_ids: Sequence[int]
) -> bool:
    if not role_ids or not menu_ids:
        return False
    stmt = (
        select(role_menu.c.id)
        .where(
            scope.where(role_menu),
            not_deleted(role_menu),
            role_menu.c.role_id.in_(list(role_ids)),
            role_menu.c.menu_id.in_(list(menu_ids)),
        )
        .limit(1)
    )
    return (await session.execute(stmt)).first() is not None


async def select_all_menu_ids(session: AsyncSession) -> list[int]:
    """MenuMapper#selectList()。"""
    stmt = select(menu.c.id).where(not_deleted(menu)).order_by(menu.c.id)
    return list((await session.execute(stmt)).scalars())


async def select_menu_ids_by_permission(session: AsyncSession, permission: str) -> list[int]:
    """MenuMapper#selectListByPermission。"""
    stmt = select(menu.c.id).where(not_deleted(menu), menu.c.permission == permission).order_by(menu.c.id)
    return list((await session.execute(stmt)).scalars())


async def select_menus_by_ids(session: AsyncSession, ids: Sequence[int]) -> list[RowMapping]:
    """MenuMapper#selectByIds，按主键升序。"""
    result: list[RowMapping] = []
    id_list = list(ids)
    for start in range(0, len(id_list), _IN_BATCH):
        stmt = (
            select(menu).where(not_deleted(menu), menu.c.id.in_(id_list[start : start + _IN_BATCH])).order_by(menu.c.id)
        )
        result.extend((await session.execute(stmt)).mappings())
    return result


# ---------- 角色 ----------


def _role_select(scope: TenantScope, *conditions: ColumnElement[bool]) -> Select[Any]:
    return select(role).where(scope.where(role), not_deleted(role), *conditions)


async def select_role_one(
    session: AsyncSession, scope: TenantScope, *conditions: ColumnElement[bool]
) -> RowMapping | None:
    """selectById、selectByName、selectByCode（selectOne：多于一行按系统异常）。"""
    return await one_mapping(session, _role_select(scope, *conditions).order_by(role.c.id))


async def select_role_page(
    session: AsyncSession,
    scope: TenantScope,
    page: PageParam,
    name: str | None,
    code: str | None,
    status: int | None,
    create_time: TimeRange,
) -> PageResult[RowMapping]:
    """RoleMapper#selectPage：likeIfPresent name、code，eqIfPresent status，betweenIfPresent createTime，
    按 sort 升序。"""
    stmt = _role_select(
        scope,
        like_if_present(role.c.name, name),
        like_if_present(role.c.code, code),
        eq_if_present(role.c.status, status),
        between_if_present(role.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [role.c.sort.asc(), role.c.id.asc()], page)


async def select_roles_by_status(session: AsyncSession, scope: TenantScope, status: int) -> list[RowMapping]:
    stmt = _role_select(scope, role.c.status == status).order_by(role.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_roles(session: AsyncSession, scope: TenantScope) -> list[RowMapping]:
    """RoleMapper#selectList()：租户内全部角色，按主键升序。"""
    stmt = _role_select(scope).order_by(role.c.id)
    return list((await session.execute(stmt)).mappings())


async def insert_role(
    session: AsyncSession, scope: TenantScope, values: dict[str, Any], now: datetime, operator: int | None
) -> int:
    row = {**values, "tenant_id": scope.insert_id(), **audit_values(now, operator, insert=True)}
    # RoleServiceImpl#createRole 有 @Transactional：负数编号回填越界时整体回滚
    return await insert_returning_id(session, insert(role).values(row), rollback_on_key_overflow=True)


async def update_role(
    session: AsyncSession, scope: TenantScope, role_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    stmt = (
        update(role)
        .where(scope.where(role), not_deleted(role), role.c.id == role_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_roles(
    session: AsyncSession, scope: TenantScope, ids: Sequence[int], now: datetime, operator: int | None
) -> None:
    """deleteById、deleteByIds。"""
    if not ids:
        return
    await session.execute(mark_deleted_by(role, now, operator, scope.where(role), role.c.id.in_(list(ids))))


async def delete_role_grants(session: AsyncSession, scope: TenantScope, role_id: int) -> None:
    """PermissionServiceImpl#processRoleDeleted：删除角色的用户授权与菜单授权。"""
    await session.execute(mark_deleted(user_role, scope.where(user_role), user_role.c.role_id == role_id))
    await session.execute(mark_deleted(role_menu, scope.where(role_menu), role_menu.c.role_id == role_id))


# ---------- 菜单 ----------


async def select_menu_one(session: AsyncSession, *conditions: ColumnElement[bool]) -> RowMapping | None:
    """selectById、selectByParentIdAndName、selectByComponentName（selectOne：多于一行按系统异常）。"""
    return await one_mapping(session, select(menu).where(not_deleted(menu), *conditions).order_by(menu.c.id))


async def count_menu_children(session: AsyncSession, parent_id: int | None) -> int:
    """MenuMapper#selectCountByParentId；parent_id 为 null 时 `parent_id = NULL` 不匹配任何行。"""
    if parent_id is None:
        return 0
    stmt = select(func.count()).select_from(menu).where(not_deleted(menu), menu.c.parent_id == parent_id)
    return int((await session.execute(stmt)).scalar_one())


async def select_menu_list(session: AsyncSession, name: str | None, status: int | None) -> list[RowMapping]:
    """MenuMapper#selectList(MenuListReqVO)：likeIfPresent name，eqIfPresent status。"""
    stmt = (
        select(menu)
        .where(not_deleted(menu), like_if_present(menu.c.name, name), eq_if_present(menu.c.status, status))
        .order_by(menu.c.id)
    )
    return list((await session.execute(stmt)).mappings())


async def insert_menu(session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(menu).values(row))


async def update_menu(
    session: AsyncSession, menu_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    stmt = (
        update(menu)
        .where(not_deleted(menu), menu.c.id == menu_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_menus(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    """deleteById、deleteByIds。"""
    if not ids:
        return
    await session.execute(mark_deleted_by(menu, now, operator, menu.c.id.in_(list(ids))))


async def delete_role_menus_by_menu(session: AsyncSession, scope: TenantScope, menu_id: int) -> None:
    """PermissionServiceImpl#processMenuDeleted：system_role_menu 带租户，只删除当前租户的授权（与 Java 一致）。"""
    await session.execute(mark_deleted(role_menu, scope.where(role_menu), role_menu.c.menu_id == menu_id))


# ---------- 授权 ----------


async def insert_role_menus(
    session: AsyncSession,
    scope: TenantScope,
    role_id: int,
    menu_ids: Sequence[int],
    now: datetime,
    operator: int | None,
) -> None:
    for menu_id in menu_ids:
        row = {
            "role_id": role_id,
            "menu_id": menu_id,
            "tenant_id": scope.insert_id(),
            **audit_values(now, operator, insert=True),
        }
        await insert_returning_id(session, insert(role_menu).values(row))


async def delete_role_menus(session: AsyncSession, scope: TenantScope, role_id: int, menu_ids: Sequence[int]) -> None:
    """RoleMenuMapper#deleteListByRoleIdAndMenuIds。"""
    if not menu_ids:
        return
    await session.execute(
        mark_deleted(
            role_menu,
            scope.where(role_menu),
            role_menu.c.role_id == role_id,
            role_menu.c.menu_id.in_(list(menu_ids)),
        )
    )


async def insert_user_roles(
    session: AsyncSession,
    scope: TenantScope,
    user_id: int,
    role_ids: Sequence[int],
    now: datetime,
    operator: int | None,
) -> None:
    for role_id in role_ids:
        row = {
            "user_id": user_id,
            "role_id": role_id,
            "tenant_id": scope.insert_id(),
            **audit_values(now, operator, insert=True),
        }
        await insert_returning_id(session, insert(user_role).values(row))


async def delete_user_roles(session: AsyncSession, scope: TenantScope, user_id: int, role_ids: Sequence[int]) -> None:
    """UserRoleMapper#deleteListByUserIdAndRoleIdIds。"""
    if not role_ids:
        return
    await session.execute(
        mark_deleted(
            user_role,
            scope.where(user_role),
            user_role.c.user_id == user_id,
            user_role.c.role_id.in_(list(role_ids)),
        )
    )


async def delete_user_roles_by_user(session: AsyncSession, scope: TenantScope, user_id: int) -> None:
    """PermissionServiceImpl#processUserDeleted。"""
    await session.execute(mark_deleted(user_role, scope.where(user_role), user_role.c.user_id == user_id))


# ---------- 租户的菜单范围 ----------


async def select_tenant_package_id(session: AsyncSession, tenant_id: int, *, lock: bool) -> int | None:
    """租户的套餐编号；lock 时加共享锁（FOR SHARE；Oracle 没有行级共享锁，为 FOR UPDATE，且不能与行数限制同用）。
    租户不存在时为 None。"""
    stmt = select(tenant.c.package_id).where(not_deleted(tenant), tenant.c.id == tenant_id)
    if lock:
        stmt = stmt.with_for_update(read=True)
    row = (await session.execute(stmt)).first()
    return None if row is None else int(row[0])


async def select_package_menu_ids_text(
    session: AsyncSession, package_id: int, *, lock: bool
) -> tuple[bool, str | None]:
    """套餐的 menu_ids 列原文；lock 时加共享锁。返回 (是否存在, 原文)。"""
    stmt = select(tenant_package.c.menu_ids).where(not_deleted(tenant_package), tenant_package.c.id == package_id)
    if lock:
        stmt = stmt.with_for_update(read=True)
    row = (await session.execute(stmt)).first()
    if row is None:
        return False, None
    text: str | None = row[0]
    return True, text
