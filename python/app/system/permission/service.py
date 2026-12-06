"""权限判定与登录用户的菜单，对应 Java PermissionServiceImpl、RoleServiceImpl、MenuServiceImpl（本阶段用到的部分）。

与 Java 的差异：Java 用 Spring Cache（user_role_ids、role、permission_menu_ids、menu_role_ids）缓存 1 小时；
首版每次查库，角色与授权变更提交后立即生效。
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import RowMapping

from app.framework.db import Database
from app.framework.tenant import TenantScope
from app.system.error_code import MENU_ID_ROOT, ROLE_CODE_SUPER_ADMIN, STATUS_DISABLE, STATUS_ENABLE
from app.system.permission import repository


def distinct(values: Sequence[int]) -> list[int]:
    return list(dict.fromkeys(values))


def enable_roles(roles: Sequence[RowMapping]) -> list[RowMapping]:
    return [item for item in roles if item["status"] == STATUS_ENABLE]


def has_any_super_admin(roles: Sequence[RowMapping]) -> bool:
    return any(item["code"] == ROLE_CODE_SUPER_ADMIN for item in roles)


def filter_disable_menus(menus: Sequence[RowMapping]) -> list[RowMapping]:
    """MenuServiceImpl#filterDisableMenus：剔除自身禁用、父菜单不在列表中或父菜单被剔除的菜单。"""
    by_id = {item["id"]: item for item in menus}
    cache: dict[int, bool] = {}

    def disabled(item: RowMapping, depth: int) -> bool:
        cached = cache.get(item["id"])
        if cached is not None:
            return cached
        if item["status"] == STATUS_DISABLE or depth > len(by_id):
            result = True
        elif item["parent_id"] == MENU_ID_ROOT:
            result = False
        else:
            parent = by_id.get(item["parent_id"])
            result = parent is None or disabled(parent, depth + 1)
        cache[item["id"]] = result
        return result

    return [item for item in menus if not disabled(item, 0)]


class PermissionService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def get_user_role_id_list_by_user_id(self, scope: TenantScope, user_id: int) -> list[int]:
        async with self._db.session() as session:
            return distinct(await repository.select_user_role_ids(session, scope, user_id))

    async def get_role_list(self, scope: TenantScope, ids: Sequence[int]) -> list[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_roles_by_ids(session, scope, ids)

    async def get_enable_user_role_list(self, scope: TenantScope, user_id: int) -> list[RowMapping]:
        ids = await self.get_user_role_id_list_by_user_id(scope, user_id)
        return enable_roles(await self.get_role_list(scope, ids))

    async def has_any_permissions(self, scope: TenantScope, user_id: int, permissions: Sequence[str]) -> bool:
        """PermissionServiceImpl#hasAnyPermissions：权限为空时通过；没有启用角色时拒绝；任一权限对应的菜单授予了
        用户任一角色时通过；否则看是否有超级管理员角色。不看菜单状态（与 Java 一致）。"""
        if not permissions:
            return True
        roles = await self.get_enable_user_role_list(scope, user_id)
        if not roles:
            return False
        role_ids = [item["id"] for item in roles]
        async with self._db.session() as session:
            for permission in permissions:
                menu_ids = await repository.select_menu_ids_by_permission(session, permission)
                if await repository.exists_role_menu(session, scope, role_ids, menu_ids):
                    return True
        return has_any_super_admin(roles)

    async def get_role_menu_list_by_role_id(self, scope: TenantScope, roles: Sequence[RowMapping]) -> list[int]:
        """PermissionServiceImpl#getRoleMenuListByRoleId：超级管理员取全部菜单，否则取角色授予的菜单。"""
        if not roles:
            return []
        async with self._db.session() as session:
            if has_any_super_admin(roles):
                return await repository.select_all_menu_ids(session)
            return distinct(
                await repository.select_menu_ids_by_role_ids(session, scope, [item["id"] for item in roles])
            )

    async def get_menu_list(self, ids: Sequence[int]) -> list[RowMapping]:
        if not ids:
            return []
        async with self._db.session() as session:
            return await repository.select_menus_by_ids(session, ids)
