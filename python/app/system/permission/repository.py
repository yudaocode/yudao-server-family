"""角色、菜单与授权的查询。system_user_role、system_role、system_role_menu 带租户；system_menu 是 @TenantIgnore 的
MenuDO，没有 tenant_id 列。"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import RowMapping, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.db import not_deleted
from app.framework.tenant import TenantScope
from app.system.models.tables import menu, role, role_menu, user_role

_IN_BATCH = 1000


async def select_user_role_ids(session: AsyncSession, scope: TenantScope, user_id: int) -> list[int]:
    """UserRoleMapper#selectListByUserId。"""
    stmt = (
        select(user_role.c.role_id)
        .where(scope.where(user_role), not_deleted(user_role), user_role.c.user_id == user_id)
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
