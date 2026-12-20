"""角色菜单与用户角色的授权，对应 Java PermissionServiceImpl 的 assignRoleMenu、assignUserRole（权限判定与查询留在
父层 permission.service）。

与 Java 的差异：Java 用 Spring Cache 缓存授权结果；首版每次查库，授权变更提交后立即生效。
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.util.collection import hash_set_order
from app.framework.db import Database
from app.framework.tenant import TenantScope
from app.system.permission import repository
from app.system.permission.service import NullMemberError, PermissionService


def subtract(a: Sequence[int], b: Sequence[int]) -> list[int]:
    """CollUtil.subtract：a 中不在 b 里的元素（保持 a 的顺序）。"""
    exclude = set(b)
    return [item for item in a if item not in exclude]


class PermissionGrantService:
    def __init__(self, database: Database, permissions: PermissionService) -> None:
        self._db = database
        self._permissions = permissions

    async def assign_role_menu_in_tenant(
        self, scope: TenantScope, operator: int | None, role_id: int, menu_ids: Sequence[int | None] | None
    ) -> None:
        """PermissionController#assignRoleMenu + PermissionServiceImpl#assignRoleMenu：按当前租户的菜单范围过滤后授权
        （系统租户过滤掉不存在的菜单；null 成员在 removeIf 时去掉，除非历史套餐的菜单也含 null，那时保留并在写入时
        失败）。menu_ids 为 None（JSON 显式 null）时 Java 在 removeIf 上 NPE。

        一致性（与 Go 参照相同的增强，Java 在事务外过滤）：READ COMMITTED 事务里先对租户行、套餐行加共享锁再读菜单
        范围，然后写角色菜单；并发的套餐缩减、租户换套餐先持有对应行的写锁。锁序为租户行 → 套餐行 → 角色菜单行。
        """
        async with self._db.session() as session, session.begin():
            await session.connection(execution_options={"isolation_level": "READ COMMITTED"})
            allowed = set(await self._permissions.tenant_menu_ids_in(session, scope, lock=True))
            if menu_ids is None:
                raise NullMemberError("menuIds 为 null（removeIf NPE）")
            filtered = [item for item in menu_ids if item in allowed]
            await self.assign_role_menu(session, scope, operator, role_id, filtered)

    async def assign_role_menu(
        self,
        session: AsyncSession,
        scope: TenantScope,
        operator: int | None,
        role_id: int,
        menu_ids: Sequence[int | None],
    ) -> None:
        """PermissionServiceImpl#assignRoleMenu：在调用方事务里按差集新增、删除角色的菜单授权；不校验角色与菜单是否
        存在。含 null 成员（来自历史套餐的菜单）时 Java 新增 menu_id 为 NULL 的行违反 NOT NULL、整体回滚，这里在
        写入前按系统异常抛出，由调用方事务回滚。"""
        current = hash_set_order(await repository.select_menu_ids_by_role_ids(session, scope, [role_id]))
        if any(item is None for item in menu_ids):
            raise NullMemberError("角色菜单的 menuIds 含 null（menu_id 不能为空）")
        wanted = hash_set_order(item for item in menu_ids if item is not None)
        now = self._db.now()
        await repository.insert_role_menus(session, scope, role_id, subtract(wanted, current), now, operator)
        await repository.delete_role_menus(session, scope, role_id, subtract(current, wanted))

    async def assign_admin_user_role(
        self, scope: TenantScope, operator: int | None, user_id: int, role_ids: Sequence[int | None] | None
    ) -> None:
        """PermissionController#assignUserRole → PermissionServiceImpl#assignUserRole（@DSTransactional）。roleIds 为
        null 时 CollUtil.subtract 按空集合处理（删除全部角色）；含 null 成员时 Java 插入 role_id 为 NULL 的行失败、
        整体回滚，这里不写库直接按系统异常返回。"""
        values = list(role_ids or [])
        if any(item is None for item in values):
            raise NullMemberError("分配用户角色的 roleIds 含 null（role_id 不能为空）")
        async with self._db.session() as session, session.begin():
            await self.assign_user_role(
                session, scope, operator, user_id, [item for item in values if item is not None]
            )

    async def assign_user_role(
        self, session: AsyncSession, scope: TenantScope, operator: int | None, user_id: int, role_ids: Sequence[int]
    ) -> None:
        """PermissionServiceImpl#assignUserRole：在调用方事务里按差集新增、删除用户的角色；不校验用户与角色是否存在。"""
        current = hash_set_order(await repository.select_user_role_ids(session, scope, user_id))
        wanted = hash_set_order(role_ids)
        now = self._db.now()
        await repository.insert_user_roles(session, scope, user_id, subtract(wanted, current), now, operator)
        await repository.delete_user_roles(session, scope, user_id, subtract(current, wanted))
