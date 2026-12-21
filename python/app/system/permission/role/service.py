"""角色，对应 Java RoleServiceImpl。

与 Java 的差异：不缓存角色（Java `role` 缓存 1 小时），变更提交后立即生效；操作日志在事务提交后写入（Java 由
mzt-biz-log 在方法返回后异步写入）。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.enums import STATUS_ENABLE
from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.common.util.collection import dump_long_set
from app.framework.common.util.text import has_text
from app.framework.db import Database, auto_id
from app.framework.operatelog import Diff, OperateLogWriter, OperateRecord, OperateRequest, dispatch
from app.framework.tenant import TenantScope
from app.framework.web.params import LongList, TimeRange
from app.system.enums import (
    DATA_SCOPE_ALL,
    LOG_ROLE_CREATE_SUB_TYPE,
    LOG_ROLE_DELETE_SUB_TYPE,
    LOG_ROLE_TYPE,
    LOG_ROLE_UPDATE_SUB_TYPE,
    ROLE_ADMIN_CODE_ERROR,
    ROLE_CAN_NOT_UPDATE_SYSTEM_TYPE_ROLE,
    ROLE_CODE_DUPLICATE,
    ROLE_CODE_SUPER_ADMIN,
    ROLE_IS_DISABLE,
    ROLE_NAME_DUPLICATE,
    ROLE_NOT_EXISTS,
    ROLE_TYPE_CUSTOM,
    ROLE_TYPE_SYSTEM,
)
from app.system.models.tables import role
from app.system.permission import repository
from app.system.permission.schemas import RoleSaveReqVO


def _text(value: int | None) -> str | None:
    return None if value is None else str(value)


class RoleService:
    def __init__(self, database: Database, logs: OperateLogWriter | None) -> None:
        self._db = database
        self._logs = logs

    async def create_admin_role(self, scope: TenantScope, request: OperateRequest, req: RoleSaveReqVO) -> int:
        """RoleController#createRole → RoleServiceImpl#createRole（@Transactional）：提交后写「创建角色」操作日志。"""
        async with self._db.session() as session, session.begin():
            role_id, record = await self.create_role(session, scope, request.user_id, req, None)
        await dispatch(self._logs, scope.tenant_id, request, record)
        return role_id

    async def create_role(
        self,
        session: AsyncSession,
        scope: TenantScope,
        operator: int | None,
        req: RoleSaveReqVO,
        role_type: int | None,
    ) -> tuple[int, OperateRecord]:
        """RoleServiceImpl#createRole：在调用方事务里插入角色，返回编号与「创建角色」操作日志。role_type 为 None 时为
        自定义角色；status 为 None 时为开启；数据范围固定为全部；请求带正数 id 时照写主键（BeanUtils 同名映射）。"""
        name, code = req.name or "", req.code or ""
        await self._validate_role_duplicate(session, scope, name, code, None)
        values: dict[str, Any] = {
            "name": name,
            "code": code,
            "sort": req.sort or 0,
            "status": STATUS_ENABLE if req.status is None else req.status,
            "type": ROLE_TYPE_CUSTOM if role_type is None else role_type,
            "data_scope": DATA_SCOPE_ALL,
            **auto_id(req.id),
        }
        if req.remark is not None:
            values["remark"] = req.remark
        role_id = await repository.insert_role(session, scope, values, self._db.now(), operator)
        record = OperateRecord(LOG_ROLE_TYPE, LOG_ROLE_CREATE_SUB_TYPE, role_id, f"创建了角色【{name}】")
        return role_id, record

    async def update_role(self, scope: TenantScope, request: OperateRequest, req: RoleSaveReqVO) -> None:
        """RoleServiceImpl#updateRole：只写非 null 的字段；操作日志的角色名取修改前的值，差异按 RoleSaveReqVO 的
        @DiffLogField 字段比较修改前的角色与请求。"""
        async with self._db.session() as session, session.begin():
            old = await self._validate_role_for_update(session, scope, req.id)
            await self._validate_role_duplicate(session, scope, req.name or "", req.code or "", req.id)
            values = {
                column: value
                for column, value in (
                    ("name", req.name),
                    ("code", req.code),
                    ("sort", req.sort),
                    ("status", req.status),
                    ("remark", req.remark),
                )
                if value is not None
            }
            await repository.update_role(session, scope, old["id"], values, self._db.now(), request.user_id)
            diff = (
                Diff()
                .scalar("name", "角色名称", old["name"], req.name)
                .scalar("code", "角色标志", old["code"], req.code)
                .scalar("sort", "显示顺序", _text(old["sort"]), _text(req.sort))
                .scalar("status", "状态", _text(old["status"]), _text(req.status))
                .scalar("remark", "备注", old["remark"], req.remark)
            )
            record = OperateRecord(
                LOG_ROLE_TYPE, LOG_ROLE_UPDATE_SUB_TYPE, old["id"], f"更新了角色【{old['name']}】: {diff.text()}"
            )
        await dispatch(self._logs, scope.tenant_id, request, record)

    async def update_role_data_scope(
        self,
        scope: TenantScope,
        operator: int | None,
        role_id: int,
        data_scope: int,
        dept_ids: Sequence[int | None] | None,
    ) -> None:
        """RoleServiceImpl#updateRoleDataScope：dept_ids 为 None（JSON 显式 null）时不改该列；成员里的 null 照 Java
        JacksonTypeHandler 原样保存（读取时对外原样返回，按部门过滤时系统异常）。"""
        async with self._db.session() as session, session.begin():
            await self._validate_role_for_update(session, scope, role_id)
            values: dict[str, Any] = {"data_scope": data_scope}
            if dept_ids is not None:
                values["data_scope_dept_ids"] = dump_long_set(dept_ids)
            await repository.update_role(session, scope, role_id, values, self._db.now(), operator)

    async def delete_role(self, scope: TenantScope, request: OperateRequest, role_id: int) -> None:
        """RoleServiceImpl#deleteRole：同一事务里删除角色及其用户、菜单授权，提交后写「删除角色」操作日志。"""
        async with self._db.session() as session, session.begin():
            row = await self._validate_role_for_update(session, scope, role_id)
            await repository.delete_roles(session, scope, [role_id], self._db.now(), request.user_id)
            await repository.delete_role_grants(session, scope, role_id)
            record = OperateRecord(LOG_ROLE_TYPE, LOG_ROLE_DELETE_SUB_TYPE, role_id, f"删除了角色【{row['name']}】")
        await dispatch(self._logs, scope.tenant_id, request, record)

    async def delete_role_list(self, scope: TenantScope, operator: int | None, ids: LongList) -> None:
        """RoleServiceImpl#deleteRoleList：没有操作日志。ids 含 null 成员时，Java 按顺序校验到 null 报「角色不存在」
        （selectById(null) 为 null），之前的成员照常校验。"""
        async with self._db.session() as session, session.begin():
            for role_id in ids.before_null():
                await self._validate_role_for_update(session, scope, role_id)
            if ids.has_null:
                raise ServiceException.of(ROLE_NOT_EXISTS)
            await repository.delete_roles(session, scope, ids.values, self._db.now(), operator)
            for role_id in ids.values:
                await repository.delete_role_grants(session, scope, role_id)

    async def _validate_role_duplicate(
        self, session: AsyncSession, scope: TenantScope, name: str, code: str, role_id: int | None
    ) -> None:
        """RoleServiceImpl#validateRoleDuplicate。"""
        if code == ROLE_CODE_SUPER_ADMIN:
            raise ServiceException.of(ROLE_ADMIN_CODE_ERROR, code)
        found = await repository.select_role_one(session, scope, role.c.name == name)
        if found is not None and found["id"] != role_id:
            raise ServiceException.of(ROLE_NAME_DUPLICATE, name)
        if not has_text(code):
            return
        found = await repository.select_role_one(session, scope, role.c.code == code)
        if found is not None and found["id"] != role_id:
            raise ServiceException.of(ROLE_CODE_DUPLICATE, code)

    async def _validate_role_for_update(
        self, session: AsyncSession, scope: TenantScope, role_id: int | None
    ) -> RowMapping:
        """RoleServiceImpl#validateRoleForUpdate：存在且不是系统内置角色。"""
        if role_id is None:
            raise ServiceException.of(ROLE_NOT_EXISTS)
        row = await repository.select_role_one(session, scope, role.c.id == role_id)
        if row is None:
            raise ServiceException.of(ROLE_NOT_EXISTS)
        if row["type"] == ROLE_TYPE_SYSTEM:
            raise ServiceException.of(ROLE_CAN_NOT_UPDATE_SYSTEM_TYPE_ROLE)
        return row

    async def get_role(self, scope: TenantScope, role_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_role_one(session, scope, role.c.id == role_id)

    async def get_role_page(
        self,
        scope: TenantScope,
        page: PageParam,
        name: str | None,
        code: str | None,
        status: int | None,
        create_time: TimeRange,
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_role_page(session, scope, page, name, code, status, create_time)

    async def get_simple_role_list(self, scope: TenantScope) -> list[RowMapping]:
        """RoleController#getSimpleRoleList：开启的角色，按 sort 稳定排序。"""
        async with self._db.session() as session:
            rows = await repository.select_roles_by_status(session, scope, STATUS_ENABLE)
        return sorted(rows, key=lambda row: row["sort"])

    async def validate_role_list(self, session: AsyncSession, scope: TenantScope, ids: Sequence[int]) -> None:
        """RoleServiceImpl#validateRoleList：每个角色存在且开启。"""
        if not ids:
            return
        found = {row["id"]: row for row in await repository.select_roles_by_ids(session, scope, ids)}
        for role_id in ids:
            row = found.get(role_id)
            if row is None:
                raise ServiceException.of(ROLE_NOT_EXISTS)
            if row["status"] != STATUS_ENABLE:
                raise ServiceException.of(ROLE_IS_DISABLE, row["name"])
