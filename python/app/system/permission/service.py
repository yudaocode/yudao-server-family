"""权限判定、角色菜单与用户角色的查询、部门数据权限，对应 Java PermissionServiceImpl（以及权限判定用到的
RoleServiceImpl、MenuServiceImpl 查询）。授权（assignRoleMenu、assignUserRole）在 permission.grant。

与 Java 的差异：Java 用 Spring Cache（user_role_ids、role、permission_menu_ids、menu_role_ids）缓存 1 小时；
首版每次查库，角色与授权变更提交后立即生效。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.enums import STATUS_DISABLE, STATUS_ENABLE
from app.framework.common.util.collection import hash_set_order, parse_long_set_keep_null
from app.framework.datapermission import DeptDataPermission
from app.framework.db import Database
from app.framework.tenant import TenantScope
from app.system.dept.service import DeptService
from app.system.enums import (
    DATA_SCOPE_ALL,
    DATA_SCOPE_DEPT_AND_CHILD,
    DATA_SCOPE_DEPT_CUSTOM,
    DATA_SCOPE_DEPT_ONLY,
    DATA_SCOPE_SELF,
    ROLE_CODE_SUPER_ADMIN,
)
from app.system.models.tables import MENU_ID_ROOT, PACKAGE_ID_SYSTEM, role
from app.system.permission import repository
from app.system.user import repository as user_repository

logger = logging.getLogger(__name__)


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


class NoTenantError(RuntimeError):
    """没有租户上下文（TenantContextHolder.getRequiredTenantId），按系统异常处理。"""


class TenantMissingError(RuntimeError):
    """当前租户或其套餐不存在：Java TenantServiceImpl#handleTenantMenu 拆箱 NPE，按系统异常处理。"""


class NullMemberError(RuntimeError):
    """请求的集合里有 Java 在后续步骤上失败的 null 成员（如插入 role_id 为 NULL 的用户角色），按系统异常处理。"""


class PermissionService:
    def __init__(self, database: Database, depts: DeptService) -> None:
        self._db = database
        self._depts = depts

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

    async def has_any_roles(self, scope: TenantScope, user_id: int, codes: Sequence[str]) -> bool:
        """PermissionServiceImpl#hasAnyRoles：用户的开启角色里有任一角色标识。"""
        if not codes:
            return True
        roles = await self.get_enable_user_role_list(scope, user_id)
        return any(item["code"] in codes for item in roles)

    async def tenant_menu_ids(self, scope: TenantScope) -> list[int | None]:
        """TenantServiceImpl#handleTenantMenu 的菜单范围：系统租户（套餐编号 0）为全部菜单，其它租户为套餐的菜单。"""
        async with self._db.session() as session:
            return await self.tenant_menu_ids_in(session, scope, lock=False)

    async def tenant_menu_ids_in(self, session: AsyncSession, scope: TenantScope, *, lock: bool) -> list[int | None]:
        """在调用方的连接里取租户的菜单范围。lock 时对租户行、套餐行加共享锁（FOR SHARE），与租户换套餐、套餐改菜单
        的写锁串行（授权见 permission.grant）。历史套餐的 null 成员与 Java 一样保留（菜单编号不会与 null 匹配，只影响
        请求里的 null 成员是否被过滤）。"""
        if scope.tenant_id is None:
            raise NoTenantError("没有租户上下文")
        package_id = await repository.select_tenant_package_id(session, scope.tenant_id, lock=lock)
        if package_id is None:
            raise TenantMissingError("当前租户不存在")
        if package_id == PACKAGE_ID_SYSTEM:
            return [*await repository.select_all_menu_ids(session)]
        found, text = await repository.select_package_menu_ids_text(session, package_id, lock=lock)
        if not found:
            raise TenantMissingError("租户套餐不存在")
        return parse_long_set_keep_null(text) or []

    @staticmethod
    async def user_roles_in(session: AsyncSession, scope: TenantScope, user_id: int) -> list[RowMapping]:
        """在调用方的连接里取用户的全部角色（不看角色状态），按角色主键升序。"""
        ids = distinct(await repository.select_user_role_ids(session, scope, user_id))
        return await repository.select_roles_by_ids(session, scope, ids)

    async def get_user_ids_by_role_id(self, scope: TenantScope, role_id: int) -> list[int]:
        """PermissionServiceImpl#getUserRoleIdListByRoleId。"""
        async with self._db.session() as session:
            return distinct(await repository.select_user_ids_by_role_id(session, scope, role_id))

    async def process_user_deleted(self, session: AsyncSession, scope: TenantScope, user_id: int) -> None:
        """PermissionServiceImpl#processUserDeleted。"""
        await repository.delete_user_roles_by_user(session, scope, user_id)

    async def get_role_menu_ids(self, scope: TenantScope, role_id: int) -> list[int]:
        """PermissionServiceImpl#getRoleMenuListByRoleId(roleId)：角色是超级管理员（不看状态）时为全部菜单；按 Java
        HashSet 的顺序。"""
        async with self._db.session() as session:
            found = await repository.select_role_one(session, scope, role.c.id == role_id)
            return await self.role_menu_ids_in(session, scope, role_id, found)

    @staticmethod
    async def role_menu_ids_in(
        session: AsyncSession, scope: TenantScope, role_id: int, found: RowMapping | None
    ) -> list[int]:
        """在调用方的连接里取角色的菜单（found 为该角色的行，不存在时为 None）：超级管理员为全部菜单。"""
        if found is not None and found["code"] == ROLE_CODE_SUPER_ADMIN:
            return hash_set_order(await repository.select_all_menu_ids(session))
        return hash_set_order(await repository.select_menu_ids_by_role_ids(session, scope, [role_id]))

    @staticmethod
    async def all_roles_in(session: AsyncSession, scope: TenantScope) -> list[RowMapping]:
        """RoleServiceImpl#getRoleList()：在调用方的连接里取租户内全部角色。"""
        return await repository.select_roles(session, scope)

    async def get_user_role_ids(self, scope: TenantScope, user_id: int) -> list[int]:
        """PermissionServiceImpl#getUserRoleIdListByUserId：按 Java HashSet 的顺序。"""
        async with self._db.session() as session:
            return hash_set_order(await repository.select_user_role_ids(session, scope, user_id))

    async def get_dept_data_permission(self, scope: TenantScope, user_id: int) -> DeptDataPermission:
        """PermissionServiceImpl#getDeptDataPermission（@DataPermission(enable = false)）：没有启用角色时只能看自己；
        各角色的数据范围取并集。用户不存在时 Java 拆箱 NPE，按系统异常处理。"""
        roles = await self.get_enable_user_role_list(scope, user_id)
        if not roles:
            return DeptDataPermission(include_self=True)
        all_data = include_self = False
        dept_ids: dict[int | None, None] = {}
        loaded = False
        user_dept_id: int | None = None
        async with self._db.session() as session:

            async def own_dept() -> int | None:
                nonlocal loaded, user_dept_id
                if not loaded:
                    user = await user_repository.select_by_id(session, scope, user_id)
                    if user is None:
                        raise RuntimeError("获取数据权限时用户不存在（Java getUser(userId).getDeptId() NPE）")
                    loaded, user_dept_id = True, user["dept_id"]
                return user_dept_id

            for role in roles:
                data_scope = role["data_scope"]
                if data_scope is None:
                    continue
                if data_scope == DATA_SCOPE_ALL:
                    all_data = True
                elif data_scope == DATA_SCOPE_DEPT_CUSTOM:
                    # 成员原样并入（含 null），由数据权限条件按 Java 的拆箱失败处理
                    dept_ids.update(dict.fromkeys(parse_long_set_keep_null(role["data_scope_dept_ids"]) or []))
                    if (own := await own_dept()) is not None:
                        dept_ids[own] = None
                elif data_scope == DATA_SCOPE_DEPT_ONLY:
                    if (own := await own_dept()) is not None:
                        dept_ids[own] = None
                elif data_scope == DATA_SCOPE_DEPT_AND_CHILD:
                    own = await own_dept()
                    if own is None:
                        continue
                    dept_ids.update(dict.fromkeys(await self._depts.get_child_dept_ids(session, scope, own)))
                    dept_ids[own] = None
                elif data_scope == DATA_SCOPE_SELF:
                    include_self = True
                else:
                    logger.error(
                        "数据范围无法处理", extra={"userId": user_id, "roleId": role["id"], "dataScope": data_scope}
                    )
        return DeptDataPermission(all=all_data, include_self=include_self, dept_ids=tuple(dept_ids))
