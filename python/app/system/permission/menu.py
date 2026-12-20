"""菜单，对应 Java MenuServiceImpl。system_menu 是 @TenantIgnore 的全局表；删除菜单时只清理当前租户的角色菜单授权。

与 Java 的差异：不缓存菜单与权限码对应的菜单（Java `permission_menu_ids` 缓存），变更提交后立即生效。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.exception import ServiceException
from app.framework.common.util.text import is_blank
from app.framework.db import Database, auto_id
from app.framework.tenant import TenantScope
from app.framework.web.params import LongList
from app.system.error_code import (
    MENU_COMPONENT_NAME_DUPLICATE,
    MENU_EXISTS_CHILDREN,
    MENU_ID_ROOT,
    MENU_NAME_DUPLICATE,
    MENU_NOT_EXISTS,
    MENU_PARENT_ERROR,
    MENU_PARENT_NOT_DIR_OR_MENU,
    MENU_PARENT_NOT_EXISTS,
    MENU_TYPE_BUTTON,
    MENU_TYPE_DIR,
    MENU_TYPE_MENU,
    ROLE_CODE_SUPER_ADMIN,
)
from app.system.models.tables import menu
from app.system.permission import repository
from app.system.permission.schemas import MenuSaveVO
from app.system.permission.service import PermissionService


class NullMenuIdError(RuntimeError):
    """批量删除菜单的编号含 null：Java 在 processMenuDeleted(null) 的 @CacheEvict(key = "#menuId") 上因缓存键为 null
    抛 IllegalArgumentException，整体回滚，按系统异常返回。"""


def _init_menu_property(req: MenuSaveVO) -> dict[str, str | None]:
    """MenuServiceImpl#initMenuProperty：按钮的组件、组件名、图标、路由地址置空串。返回这四个列的值。"""
    if req.type == MENU_TYPE_BUTTON:
        return {"component": "", "component_name": "", "icon": "", "path": ""}
    return {"component": req.component, "component_name": req.component_name, "icon": req.icon, "path": req.path}


class MenuService:
    def __init__(self, database: Database, permissions: PermissionService) -> None:
        self._db = database
        self._permissions = permissions

    async def create_menu(self, operator: int | None, req: MenuSaveVO) -> int:
        assert req.name is not None and req.type is not None and req.sort is not None
        assert req.parent_id is not None and req.status is not None
        async with self._db.session() as session, session.begin():
            await self._validate_menu(session, req, None)
            values: dict[str, Any] = {
                "name": req.name,
                "permission": req.permission,
                "type": req.type,
                "sort": req.sort,
                "parent_id": req.parent_id,
                "status": req.status,
                "visible": req.visible,
                "keep_alive": req.keep_alive,
                "always_show": req.always_show,
                **_init_menu_property(req),
            }
            # MyBatis-Plus insert 不写 null 字段（取列默认值）；请求带正数 id 时照写主键（BeanUtils 同名映射）
            values = {key: value for key, value in values.items() if value is not None} | auto_id(req.id)
            return await repository.insert_menu(session, values, self._db.now(), operator)

    async def update_menu(self, operator: int | None, req: MenuSaveVO) -> None:
        """MenuServiceImpl#updateMenu：先校验存在（id 为 null 时 selectById 为 null），只写非 null 的字段。"""
        assert req.name is not None and req.type is not None and req.sort is not None
        assert req.parent_id is not None and req.status is not None
        async with self._db.session() as session, session.begin():
            if req.id is None or await repository.select_menu_one(session, menu.c.id == req.id) is None:
                raise ServiceException.of(MENU_NOT_EXISTS)
            await self._validate_menu(session, req, req.id)
            values: dict[str, Any] = {
                "name": req.name,
                "permission": req.permission,
                "type": req.type,
                "sort": req.sort,
                "parent_id": req.parent_id,
                "status": req.status,
                "visible": req.visible,
                "keep_alive": req.keep_alive,
                "always_show": req.always_show,
                **_init_menu_property(req),
            }
            values = {key: value for key, value in values.items() if value is not None}
            await repository.update_menu(session, req.id, values, self._db.now(), operator)

    async def _validate_menu(self, session: AsyncSession, req: MenuSaveVO, menu_id: int | None) -> None:
        assert req.parent_id is not None
        await self._validate_parent_menu(session, req.parent_id, menu_id)
        found = await repository.select_menu_one(session, menu.c.parent_id == req.parent_id, menu.c.name == req.name)
        if found is not None and found["id"] != menu_id:
            raise ServiceException.of(MENU_NAME_DUPLICATE)
        # MenuServiceImpl#validateMenuComponentName：Hutool StrUtil.isBlank 时跳过
        if is_blank(req.component_name):
            return
        found = await repository.select_menu_one(session, menu.c.component_name == req.component_name)
        if found is not None and found["id"] != menu_id:
            raise ServiceException.of(MENU_COMPONENT_NAME_DUPLICATE)

    async def _validate_parent_menu(self, session: AsyncSession, parent_id: int, child_id: int | None) -> None:
        """MenuServiceImpl#validateParentMenu：父菜单存在，且是目录或菜单。"""
        if parent_id == MENU_ID_ROOT:
            return
        if child_id is not None and parent_id == child_id:
            raise ServiceException.of(MENU_PARENT_ERROR)
        parent = await repository.select_menu_one(session, menu.c.id == parent_id)
        if parent is None:
            raise ServiceException.of(MENU_PARENT_NOT_EXISTS)
        if parent["type"] not in (MENU_TYPE_DIR, MENU_TYPE_MENU):
            raise ServiceException.of(MENU_PARENT_NOT_DIR_OR_MENU)

    async def delete_menu(self, scope: TenantScope, operator: int | None, menu_id: int) -> None:
        """MenuServiceImpl#deleteMenu：先看子菜单再看是否存在；同一事务里删除当前租户内的角色菜单授权。"""
        async with self._db.session() as session, session.begin():
            if await repository.count_menu_children(session, menu_id) > 0:
                raise ServiceException.of(MENU_EXISTS_CHILDREN)
            if await repository.select_menu_one(session, menu.c.id == menu_id) is None:
                raise ServiceException.of(MENU_NOT_EXISTS)
            await repository.delete_menus(session, [menu_id], self._db.now(), operator)
            await repository.delete_role_menus_by_menu(session, scope, menu_id)

    async def delete_menu_list(self, scope: TenantScope, operator: int | None, ids: LongList) -> None:
        """MenuServiceImpl#deleteMenuList：逐个检查子菜单（null 按 parent_id = NULL 计数为 0），null 成员按系统异常
        整体回滚（见 NullMenuIdError）。"""
        async with self._db.session() as session, session.begin():
            for menu_id in ids.values:
                if await repository.count_menu_children(session, menu_id) > 0:
                    raise ServiceException.of(MENU_EXISTS_CHILDREN)
            if ids.has_null:
                raise NullMenuIdError("批量删除菜单的编号含 null（缓存键为 null）")
            await repository.delete_menus(session, ids.values, self._db.now(), operator)
            for menu_id in ids.values:
                await repository.delete_role_menus_by_menu(session, scope, menu_id)

    async def get_menu(self, menu_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_menu_one(session, menu.c.id == menu_id)

    async def get_menu_list_by_tenant(
        self, scope: TenantScope, user_id: int, user_tenant_id: int, name: str | None, status: int | None
    ) -> list[RowMapping]:
        """MenuServiceImpl#getMenuListByTenant：登录用户在自己的租户里是超级管理员时返回全部，否则只保留当前租户
        （含切换后的访问租户）套餐里的菜单；结果按 sort 稳定排序（MenuController 排序）。"""
        async with self._db.session() as session:
            menus = await repository.select_menu_list(session, name, status)
        if not await self._permissions.has_any_roles(TenantScope.of(user_tenant_id), user_id, (ROLE_CODE_SUPER_ADMIN,)):
            allowed = set(await self._permissions.tenant_menu_ids(scope))
            menus = [row for row in menus if row["id"] in allowed]
        return sorted(menus, key=lambda row: row["sort"])
