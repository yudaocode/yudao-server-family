"""租户、租户套餐管理，对应 Java TenantServiceImpl、TenantPackageServiceImpl 的管理部分。

与 Java 的差异（与 Go 参照一致）：
- 创建租户在一个事务里完成，提交后在新租户下写「创建角色」「创建用户」操作日志（Java 由 mzt-biz-log 在方法返回后
  异步写入）；
- 并发一致性增强（Java 默认隔离级别且不加锁）：修改租户、修改套餐、删除套餐（单删、批删）在 READ COMMITTED 事务里
  先锁租户行或套餐行（FOR UPDATE，批删按编号升序）；创建租户、修改租户对套餐行加共享锁（FOR SHARE），修改租户
  换套餐时原、新套餐行按编号升序加锁；与角色菜单分配（PermissionGrantService#assign_role_menu_in_tenant 对租户行、
  套餐行加共享锁）串行。

websites 的 null 成员同 Java 以文本 null 存进库；套餐 menuIds 的 null 成员同 Java 写成 JSON `null`。

与 Go 参照的差异：删除租户、套餐按 MyBatis-Plus 3.5.18 deleteById/deleteByIds 的行为补 updater、update_time
（Go 只改 deleted 列）。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.enums import STATUS_DISABLE
from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.common.util.collection import dump_long_set, hash_set_order, parse_long_set_keep_null
from app.framework.common.util.text import is_blank
from app.framework.datapermission import DataScope
from app.framework.db import Database, TooManyResultsError, auto_id
from app.framework.operatelog import OperateLogWriter, OperateRecord, OperateRequest, dispatch
from app.framework.tenant import TenantScope
from app.framework.web.params import LongList, TimeRange
from app.system.enums import (
    ROLE_CODE_TENANT_ADMIN,
    ROLE_NAME_TENANT_ADMIN,
    ROLE_TYPE_SYSTEM,
    TENANT_CAN_NOT_UPDATE_SYSTEM,
    TENANT_NAME_DUPLICATE,
    TENANT_NOT_EXISTS,
    TENANT_PACKAGE_DISABLE,
    TENANT_PACKAGE_NAME_DUPLICATE,
    TENANT_PACKAGE_NOT_EXISTS,
    TENANT_PACKAGE_USED,
    TENANT_WEBSITE_DUPLICATE,
)
from app.system.models.tables import PACKAGE_ID_SYSTEM
from app.system.permission.grant import PermissionGrantService
from app.system.permission.role import RoleService
from app.system.permission.schemas import RoleSaveReqVO
from app.system.permission.service import PermissionService
from app.system.tenant import repository
from app.system.tenant.schemas import TenantPackageSaveReqVO, TenantSaveReqVO, write_websites
from app.system.user.admin import UserAdminService
from app.system.user.schemas import UserSaveReqVO

logger = logging.getLogger(__name__)

# TenantServiceImpl#createTenant 标注 @DataPermission(enable = false)
CREATE_IGNORE = DataScope.ignore("TenantServiceImpl#createTenant @DataPermission(enable = false)")

_READ_COMMITTED = {"isolation_level": "READ COMMITTED"}


class RoleTenantMismatchError(RuntimeError):
    """TenantServiceImpl#updateTenantRoleMenu 的兜底 Assert：角色不属于该租户。"""


class TenantAdminService:
    def __init__(
        self,
        database: Database,
        users: UserAdminService,
        roles: RoleService,
        permissions: PermissionService,
        grants: PermissionGrantService,
        logs: OperateLogWriter | None,
    ) -> None:
        self._db = database
        self._users = users
        self._roles = roles
        self._permissions = permissions
        self._grants = grants
        self._logs = logs

    # ---------- 租户 ----------

    async def create_tenant(self, request: OperateRequest, req: TenantSaveReqVO) -> int:
        """TenantServiceImpl#createTenant：一个事务里插入租户，在新租户里创建租户管理员角色（授予套餐菜单）与管理员
        账号并授角色，最后回写联系人；任一步失败全部回滚。提交后在新租户下写操作日志。"""
        assert req.name is not None and req.package_id is not None
        operator = request.user_id
        records: list[OperateRecord] = []
        async with self._db.session() as session, session.begin():
            await self._valid_name_duplicate(session, req.name, None)
            await self._valid_website_duplicate(session, req.websites, None)
            package = await self._valid_tenant_package(session, req.package_id)
            values: dict[str, Any] = {
                "name": req.name,
                "contact_name": req.contact_name,
                "status": req.status,
                "package_id": req.package_id,
                "expire_time": req.expire_time,
                "account_count": req.account_count,
                # BeanUtils 同名映射：正数 id 照写主键，管理员角色与账号建在该编号的租户下
                **auto_id(req.id),
            }
            if req.contact_mobile is not None:
                values["contact_mobile"] = req.contact_mobile
            if req.websites is not None:
                values["websites"] = write_websites(req.websites)
            now = self._db.now()
            tenant_id = await repository.insert_tenant(session, values, now, operator)
            scope = TenantScope.of(tenant_id)
            # createRole
            role_req = RoleSaveReqVO.model_construct(
                name=ROLE_NAME_TENANT_ADMIN, code=ROLE_CODE_TENANT_ADMIN, sort=0, remark="系统自动生成"
            )
            role_id, role_record = await self._roles.create_role(session, scope, operator, role_req, ROLE_TYPE_SYSTEM)
            records.append(role_record)
            # 历史套餐的菜单含 null 成员时 assign_role_menu 按系统异常抛出，租户、角色一起回滚（Java 同）
            await self._grants.assign_role_menu(
                session, scope, operator, role_id, parse_long_set_keep_null(package["menu_ids"]) or []
            )
            # createUser（TenantConvert#convert02）
            user_req = UserSaveReqVO.model_construct(
                username=req.username, password=req.password, nickname=req.contact_name, mobile=req.contact_mobile
            )
            user_id, user_record = await self._users.create_user_in(session, scope, CREATE_IGNORE, operator, user_req)
            if user_record is not None:
                records.append(user_record)
            await self._grants.assign_user_role(session, scope, operator, user_id, [role_id])
            await repository.update_tenant(session, tenant_id, {"contact_user_id": user_id}, now, operator)
        await dispatch(self._logs, tenant_id, request, *records)
        return tenant_id

    async def update_tenant(self, operator: int | None, req: TenantSaveReqVO) -> None:
        """TenantServiceImpl#updateTenant：只写非 null 的字段；套餐变化时同一事务里按新套餐调整该租户各角色的菜单。
        READ COMMITTED，先锁租户行（FOR UPDATE），再按编号升序对原、新套餐行加共享锁。"""
        assert req.name is not None and req.package_id is not None
        async with self._db.session() as session, session.begin():
            await session.connection(execution_options=_READ_COMMITTED)
            old = await self._validate_update_tenant(session, req.id, lock=True)
            await self._valid_name_duplicate(session, req.name, req.id)
            await self._valid_website_duplicate(session, req.websites, req.id)
            package = await self._lock_packages_for_update(session, old["package_id"], req.package_id)
            values: dict[str, Any] = {
                "name": req.name,
                "contact_name": req.contact_name,
                "status": req.status,
                "package_id": req.package_id,
                "expire_time": req.expire_time,
                "account_count": req.account_count,
            }
            if req.contact_mobile is not None:
                values["contact_mobile"] = req.contact_mobile
            if req.websites is not None:
                values["websites"] = write_websites(req.websites)
            await repository.update_tenant(session, old["id"], values, self._db.now(), operator)
            if old["package_id"] != req.package_id:
                menu_ids = parse_long_set_keep_null(package["menu_ids"]) or []
                await self._update_tenant_role_menu(session, operator, old["id"], menu_ids)

    async def _update_tenant_role_menu(
        self, session: AsyncSession, operator: int | None, tenant_id: int, menu_ids: Sequence[int | None]
    ) -> None:
        """TenantServiceImpl#updateTenantRoleMenu：租户管理员角色的菜单改为套餐菜单，其它角色取与套餐菜单的交集。
        历史套餐的菜单含 null 成员时，租户管理员角色的授权按系统异常失败、整体回滚（Java 同）；其它角色的交集不含
        null。"""
        scope = TenantScope.of(tenant_id)
        roles = await self._permissions.all_roles_in(session, scope)
        for row in roles:
            if row["tenant_id"] != tenant_id:
                raise RoleTenantMismatchError(f"角色({row['id']}/{row['tenant_id']}) 租户不匹配")
        allowed = set(menu_ids)
        for row in roles:
            if row["code"] == ROLE_CODE_TENANT_ADMIN:
                await self._grants.assign_role_menu(session, scope, operator, row["id"], menu_ids)
                logger.info("租户管理员的菜单改为套餐菜单", extra={"roleId": row["id"], "tenantId": tenant_id})
                continue
            current = await self._permissions.role_menu_ids_in(session, scope, row["id"], row)
            kept = [item for item in current if item in allowed]
            await self._grants.assign_role_menu(session, scope, operator, row["id"], kept)
            logger.info("角色的菜单与套餐取交集", extra={"roleId": row["id"], "tenantId": tenant_id})

    async def delete_tenant(self, operator: int | None, tenant_id: int) -> None:
        """TenantServiceImpl#deleteTenant。"""
        async with self._db.session() as session, session.begin():
            await self._validate_update_tenant(session, tenant_id, lock=False)
            await repository.delete_tenants(session, [tenant_id], self._db.now(), operator)

    async def delete_tenant_list(self, operator: int | None, ids: LongList) -> None:
        """TenantServiceImpl#deleteTenantList：按顺序校验，null 成员报「租户不存在」（selectById(null) 为 null）。"""
        async with self._db.session() as session, session.begin():
            for tenant_id in ids.before_null():
                await self._validate_update_tenant(session, tenant_id, lock=False)
            if ids.has_null:
                raise ServiceException.of(TENANT_NOT_EXISTS)
            await repository.delete_tenants(session, ids.values, self._db.now(), operator)

    async def _validate_update_tenant(self, session: AsyncSession, tenant_id: int | None, *, lock: bool) -> RowMapping:
        """TenantServiceImpl#validateUpdateTenant：存在且不是系统租户；lock 时对租户行加排他锁。"""
        if tenant_id is None:
            raise ServiceException.of(TENANT_NOT_EXISTS)
        found = await repository.select_by_id(session, tenant_id, lock="update" if lock else None)
        if found is None:
            raise ServiceException.of(TENANT_NOT_EXISTS)
        if found["package_id"] == PACKAGE_ID_SYSTEM:
            raise ServiceException.of(TENANT_CAN_NOT_UPDATE_SYSTEM)
        return found

    @staticmethod
    async def _valid_name_duplicate(session: AsyncSession, name: str, tenant_id: int | None) -> None:
        """TenantServiceImpl#validTenantNameDuplicate（selectByName 多条命中按系统异常）。"""
        rows = await repository.select_by_name(session, name)
        if len(rows) > 1:
            raise TooManyResultsError("租户名对应多条记录")
        if rows and (tenant_id is None or rows[0]["id"] != tenant_id):
            raise ServiceException.of(TENANT_NAME_DUPLICATE, name)

    @staticmethod
    async def _valid_website_duplicate(
        session: AsyncSession, websites: Sequence[str | None] | None, exclude_id: int | None
    ) -> None:
        """TenantServiceImpl#validTenantWebsiteDuplicate。null 成员的 FIND_IN_SET(NULL, …) 查不到行，跳过。"""
        for website in websites or []:
            if website is None:
                continue
            rows = await repository.select_list_by_website(session, website)
            if any(exclude_id is None or row["id"] != exclude_id for row in rows):
                raise ServiceException.of(TENANT_WEBSITE_DUPLICATE, website)

    async def get_tenant(self, tenant_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_by_id(session, tenant_id)

    async def get_tenant_page(
        self,
        page: PageParam,
        *,
        name: str | None,
        contact_name: str | None,
        contact_mobile: str | None,
        status: int | None,
        create_time: TimeRange,
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_page(
                session,
                page,
                name=name,
                contact_name=contact_name,
                contact_mobile=contact_mobile,
                status=status,
                create_time=create_time,
            )

    # ---------- 租户套餐 ----------

    @staticmethod
    async def _valid_tenant_package(session: AsyncSession, package_id: int) -> RowMapping:
        """TenantPackageServiceImpl#validTenantPackage：存在且开启。在调用方事务里对套餐行加共享锁，与套餐改菜单串行。"""
        found = await repository.select_package(session, package_id, lock="share")
        if found is None:
            raise ServiceException.of(TENANT_PACKAGE_NOT_EXISTS)
        if found["status"] == STATUS_DISABLE:
            raise ServiceException.of(TENANT_PACKAGE_DISABLE, found["name"])
        return found

    async def _lock_packages_for_update(self, session: AsyncSession, old_id: int, new_id: int) -> RowMapping:
        """修改租户时的套餐锁：校验并共享锁新套餐；套餐变化时原套餐也加共享锁（只用于互斥，不校验状态），两行按编号
        升序加锁。原套餐改菜单持有其写锁时这里等它传播完再按新套餐授权；这里先持锁时，原套餐改菜单等这里提交后按
        package_id 重新枚举，已不包含本租户。"""
        if old_id < new_id:
            await repository.select_package(session, old_id, lock="share")
        package = await self._valid_tenant_package(session, new_id)
        if old_id > new_id:
            await repository.select_package(session, old_id, lock="share")
        return package

    async def create_tenant_package(self, operator: int | None, req: TenantPackageSaveReqVO) -> int:
        """TenantPackageServiceImpl#createTenantPackage。"""
        async with self._db.session() as session, session.begin():
            await self._validate_package_name_unique(session, None, req.name)
            values: dict[str, Any] = {
                "name": req.name,
                "status": req.status,
                "menu_ids": dump_long_set(req.menu_id_values()),
                **auto_id(req.id),
            }
            if req.remark is not None:
                values["remark"] = req.remark
            return await repository.insert_package(session, values, self._db.now(), operator)

    async def update_tenant_package(self, operator: int | None, req: TenantPackageSaveReqVO) -> None:
        """TenantPackageServiceImpl#updateTenantPackage：菜单（按 HashSet 遍历顺序逐个比较）变化时，同一事务里调整使用
        该套餐的每个租户的角色菜单。READ COMMITTED，先锁套餐行（FOR UPDATE）：并发的角色菜单分配、创建租户、租户换套餐
        都先对套餐行加共享锁，它们先提交时这里等锁后读到其写入的授权与租户，这里先提交时它们读到新菜单。"""
        async with self._db.session() as session, session.begin():
            await session.connection(execution_options=_READ_COMMITTED)
            if req.id is None:
                raise ServiceException.of(TENANT_PACKAGE_NOT_EXISTS)
            old = await repository.select_package(session, req.id, lock="update")
            if old is None:
                raise ServiceException.of(TENANT_PACKAGE_NOT_EXISTS)
            await self._validate_package_name_unique(session, req.id, req.name)
            menu_ids = hash_set_order(req.menu_id_values())
            values: dict[str, Any] = {"name": req.name, "status": req.status, "menu_ids": dump_long_set(menu_ids)}
            if req.remark is not None:
                values["remark"] = req.remark
            await repository.update_package(session, old["id"], values, self._db.now(), operator)
            # CollUtil.isEqualList：库里为 null（含空白文本）与请求的集合不相等；库里含 null 成员时也不相等
            if parse_long_set_keep_null(old["menu_ids"]) == menu_ids:
                return
            for row in await repository.select_list_by_package(session, old["id"]):
                await self._update_tenant_role_menu(session, operator, row["id"], menu_ids)

    async def delete_tenant_package(self, operator: int | None, package_id: int) -> None:
        """TenantPackageServiceImpl#deleteTenantPackage。与 Java 的差异（家族补充）：READ COMMITTED，先对套餐行加排他锁
        （FOR UPDATE）再计数引用。创建租户、租户换套餐对套餐行持共享锁，删除等它们提交后计数到新租户，报「套餐使用中」；
        删除先提交时它们读到套餐不存在。Java 先计数后删除，并发时会留下引用已删除套餐的租户。"""
        async with self._db.session() as session, session.begin():
            await session.connection(execution_options=_READ_COMMITTED)
            if await repository.select_package(session, package_id, lock="update") is None:
                raise ServiceException.of(TENANT_PACKAGE_NOT_EXISTS)
            if await repository.count_by_package(session, package_id) > 0:
                raise ServiceException.of(TENANT_PACKAGE_USED)
            await repository.delete_packages(session, [package_id], self._db.now(), operator)

    async def delete_tenant_package_list(self, operator: int | None, ids: Sequence[int]) -> None:
        """TenantPackageServiceImpl#deleteTenantPackageList：不校验是否存在（null 成员按 package_id = NULL 计数为 0、
        匹配不到行，由调用方去掉）。与单删相同，先按编号升序对这些套餐行加排他锁再计数（家族补充）。"""
        async with self._db.session() as session, session.begin():
            await session.connection(execution_options=_READ_COMMITTED)
            await repository.lock_packages_for_delete(session, ids)
            for package_id in ids:
                if await repository.count_by_package(session, package_id) > 0:
                    raise ServiceException.of(TENANT_PACKAGE_USED)
            await repository.delete_packages(session, ids, self._db.now(), operator)

    @staticmethod
    async def _validate_package_name_unique(session: AsyncSession, package_id: int | None, name: str | None) -> None:
        """TenantPackageServiceImpl#validateTenantPackageNameUnique。"""
        if is_blank(name):
            return
        assert name is not None
        found = await repository.select_package_by_name(session, name)
        if found is not None and (package_id is None or found["id"] != package_id):
            raise ServiceException.of(TENANT_PACKAGE_NAME_DUPLICATE)

    async def get_tenant_package(self, package_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_package(session, package_id)

    async def get_tenant_package_page(
        self, page: PageParam, *, name: str | None, status: int | None, remark: str | None, create_time: TimeRange
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_package_page(
                session, page, name=name, status=status, remark=remark, create_time=create_time
            )

    async def get_tenant_package_list_by_status(self, status: int) -> list[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_packages_by_status(session, status)
