"""部门，对应 Java DeptServiceImpl。

与 Java 的差异：不实现 `dept_children_ids` 缓存（Java 用 Redis 缓存子部门编号，增删改时整体失效），每次查库。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.enums import STATUS_ENABLE
from app.framework.common.exception import ServiceException
from app.framework.datapermission import DataScope
from app.framework.db import Database, auto_id
from app.framework.tenant import TenantScope
from app.framework.web.params import LongList
from app.system.dept import repository
from app.system.dept.schemas import DeptSaveReqVO
from app.system.enums import (
    DEPT_EXITS_CHILDREN,
    DEPT_NAME_DUPLICATE,
    DEPT_NOT_ENABLE,
    DEPT_NOT_FOUND,
    DEPT_NOT_IN_SCOPE,
    DEPT_PARENT_ERROR,
    DEPT_PARENT_IS_CHILD,
    DEPT_PARENT_NOT_EXITS,
)
from app.system.models.tables import DEPT_PARENT_ID_ROOT

# Java 遍历父子部门时的上限 Short.MAX_VALUE
MAX_DEPTH = 32767

IGNORE_CHILDREN_CACHE = "DeptServiceImpl#getChildDeptIdListFromCache @DataPermission(enable = false)"


class DeptService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def create_dept(self, scope: TenantScope, data: DataScope, operator: int | None, req: DeptSaveReqVO) -> int:
        assert req.name is not None and req.sort is not None and req.status is not None
        parent_id = req.parent_or_root()
        async with self._db.session() as session, session.begin():
            await self._validate_parent_dept(session, scope, data, None, parent_id)
            await self._validate_name_unique(session, scope, data, None, parent_id, req.name)
            values: dict[str, Any] = {
                "name": req.name,
                "parent_id": parent_id,
                "sort": req.sort,
                "leader_user_id": req.leader_user_id,
                "phone": req.phone,
                "email": req.email,
                "status": req.status,
            }
            # MyBatis-Plus insert 不写 null 字段（取列默认值）；请求里的正数 id 照写
            values = {key: value for key, value in values.items() if value is not None} | auto_id(req.id)
            return await repository.insert_dept(session, scope, values, self._db.now(), operator)

    async def update_dept(self, scope: TenantScope, data: DataScope, operator: int | None, req: DeptSaveReqVO) -> None:
        """updateById：只写非 null 的字段；id 为 null 时 MyBatis-Plus 不更新任何行。"""
        assert req.name is not None and req.sort is not None and req.status is not None
        parent_id = req.parent_or_root()
        async with self._db.session() as session, session.begin():
            await self._validate_exists(session, scope, data, req.id)
            await self._validate_parent_dept(session, scope, data, req.id, parent_id)
            await self._validate_name_unique(session, scope, data, req.id, parent_id, req.name)
            if req.id is None:
                return
            values: dict[str, Any] = {"name": req.name, "parent_id": parent_id, "sort": req.sort, "status": req.status}
            for column, value in (("leader_user_id", req.leader_user_id), ("phone", req.phone), ("email", req.email)):
                if value is not None:
                    values[column] = value
            await repository.update_by_id(session, scope, data, req.id, values, self._db.now(), operator)

    async def delete_dept(self, scope: TenantScope, data: DataScope, operator: int | None, dept_id: int) -> None:
        async with self._db.session() as session, session.begin():
            await self._validate_exists(session, scope, data, dept_id)
            if await repository.select_count_by_parent_id(session, scope, data, dept_id) > 0:
                raise ServiceException.of(DEPT_EXITS_CHILDREN)
            await repository.delete_by_ids(session, scope, data, [dept_id], self._db.now(), operator)

    async def delete_dept_list(self, scope: TenantScope, data: DataScope, operator: int | None, ids: LongList) -> None:
        """DeptServiceImpl#deleteDeptList：先按顺序校验每个部门在数据权限范围内（跨租户访问与关闭数据权限时跳过；
        null 成员只在全部数据权限时通过，否则报「部门(null)不在…」），再逐个检查子部门（null 按 parent_id = NULL
        计数为 0），删除时 null 成员匹配不到行。"""
        before = ids.before_null()
        for dept_id in before:
            if not data.allows_dept(dept_id):
                raise ServiceException.of(DEPT_NOT_IN_SCOPE, dept_id)
        if ids.has_null and not data.allows_null_dept():
            raise ServiceException.of(DEPT_NOT_IN_SCOPE, "null")
        for dept_id in ids.values[len(before) :]:
            if not data.allows_dept(dept_id):
                raise ServiceException.of(DEPT_NOT_IN_SCOPE, dept_id)
        async with self._db.session() as session, session.begin():
            for dept_id in ids.values:
                if await repository.select_count_by_parent_id(session, scope, data, dept_id) > 0:
                    raise ServiceException.of(DEPT_EXITS_CHILDREN)
            await repository.delete_by_ids(session, scope, data, ids.values, self._db.now(), operator)

    async def _validate_exists(
        self, session: AsyncSession, scope: TenantScope, data: DataScope, dept_id: int | None
    ) -> None:
        if dept_id is None:
            return
        if await repository.select_by_id(session, scope, data, dept_id) is None:
            raise ServiceException.of(DEPT_NOT_FOUND)

    async def _validate_parent_dept(
        self, session: AsyncSession, scope: TenantScope, data: DataScope, dept_id: int | None, parent_id: int
    ) -> None:
        """DeptServiceImpl#validateParentDept：父部门存在，且不能是自己或自己的子部门。"""
        if parent_id == DEPT_PARENT_ID_ROOT:
            return
        if dept_id is not None and dept_id == parent_id:
            raise ServiceException.of(DEPT_PARENT_ERROR)
        parent = await repository.select_by_id(session, scope, data, parent_id)
        if parent is None:
            raise ServiceException.of(DEPT_PARENT_NOT_EXITS)
        if dept_id is None:
            return
        for _ in range(MAX_DEPTH):
            parent_id = parent["parent_id"]
            if parent_id == dept_id:
                raise ServiceException.of(DEPT_PARENT_IS_CHILD)
            if parent_id == DEPT_PARENT_ID_ROOT:
                break
            parent = await repository.select_by_id(session, scope, data, parent_id)
            if parent is None:
                break

    async def _validate_name_unique(
        self,
        session: AsyncSession,
        scope: TenantScope,
        data: DataScope,
        dept_id: int | None,
        parent_id: int,
        name: str,
    ) -> None:
        found = await repository.select_by_parent_id_and_name(session, scope, data, parent_id, name)
        if found is not None and (dept_id is None or found["id"] != dept_id):
            raise ServiceException.of(DEPT_NAME_DUPLICATE)

    async def get_dept(self, scope: TenantScope, data: DataScope, dept_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_by_id(session, scope, data, dept_id)

    async def get_dept_list(
        self, scope: TenantScope, data: DataScope, name: str | None, status: int | None
    ) -> list[RowMapping]:
        """DeptServiceImpl#getDeptList(reqVO)：按 sort 稳定排序。"""
        async with self._db.session() as session:
            rows = await repository.select_list(session, scope, data, name, status)
        return sorted(rows, key=lambda row: row["sort"])

    async def get_child_dept_list(
        self, session: AsyncSession, scope: TenantScope, data: DataScope, ids: Sequence[int]
    ) -> list[RowMapping]:
        """DeptServiceImpl#getChildDeptList：逐层取子部门。"""
        children: list[RowMapping] = []
        parent_ids = list(ids)
        for _ in range(MAX_DEPTH):
            rows = await repository.select_list_by_parent_ids(session, scope, data, parent_ids)
            if not rows:
                break
            children.extend(rows)
            parent_ids = [row["id"] for row in rows]
        return children

    async def get_child_dept_ids(self, session: AsyncSession, scope: TenantScope, dept_id: int) -> list[int]:
        """DeptServiceImpl#getChildDeptIdListFromCache（@DataPermission(enable = false)），不缓存。"""
        rows = await self.get_child_dept_list(session, scope, DataScope.ignore(IGNORE_CHILDREN_CACHE), [dept_id])
        return [row["id"] for row in rows]

    async def get_dept_map(
        self, scope: TenantScope, data: DataScope, ids: Sequence[int], session: AsyncSession | None = None
    ) -> dict[int, RowMapping]:
        """DeptService#getDeptMap（受数据权限约束）。"""
        unique = list(dict.fromkeys(ids))
        if not unique:
            return {}
        if session is not None:
            rows = await repository.select_by_ids(session, scope, data, unique)
        else:
            async with self._db.session() as own:
                rows = await repository.select_by_ids(own, scope, data, unique)
        return {row["id"]: row for row in rows}

    async def validate_dept_list(
        self, session: AsyncSession, scope: TenantScope, data: DataScope, ids: Sequence[int]
    ) -> None:
        """DeptServiceImpl#validateDeptList：每个部门存在且开启。"""
        if not ids:
            return
        found = {
            row["id"]: row for row in await repository.select_by_ids(session, scope, data, list(dict.fromkeys(ids)))
        }
        for dept_id in ids:
            row = found.get(dept_id)
            if row is None:
                raise ServiceException.of(DEPT_NOT_FOUND)
            if row["status"] != STATUS_ENABLE:
                raise ServiceException.of(DEPT_NOT_ENABLE, row["name"])
