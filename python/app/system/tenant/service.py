"""租户：登录前的租户查询与框架的租户校验，对应 Java TenantServiceImpl。

与 Java 的差异：Java 的 TenantFrameworkServiceImpl 缓存租户校验结果 1 分钟，这里每次查库，状态变更立即生效。
"""

from __future__ import annotations

from sqlalchemy import RowMapping

from app.framework.common.enums import STATUS_DISABLE
from app.framework.common.exception import ServiceException
from app.framework.db import Database, TooManyResultsError
from app.system.enums import TENANT_DISABLE, TENANT_EXPIRE, TENANT_NOT_EXISTS
from app.system.tenant import repository


class TenantService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def get_tenant_by_name(self, name: str) -> RowMapping | None:
        """TenantServiceImpl#getTenantByName：只看未删除的租户，不看状态与过期时间；多条命中按系统异常。"""
        async with self._db.session() as session:
            rows = await repository.select_by_name(session, name)
        if len(rows) > 1:
            raise TooManyResultsError("租户名对应多条记录")
        return rows[0] if rows else None

    async def get_tenant_list_by_status(self, status: int) -> list[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_list_by_status(session, status)

    async def get_tenant_by_website(self, website: str) -> RowMapping | None:
        """TenantServiceImpl#getTenantByWebsite：取第一个匹配的租户。"""
        async with self._db.session() as session:
            rows = await repository.select_list_by_website(session, website)
        return rows[0] if rows else None

    async def valid_tenant(self, tenant_id: int) -> None:
        """TenantServiceImpl#validTenant：存在、未禁用、未过期。"""
        async with self._db.session() as session:
            row = await repository.select_by_id(session, tenant_id)
        if row is None:
            raise ServiceException.of(TENANT_NOT_EXISTS)
        if row["status"] == STATUS_DISABLE:
            raise ServiceException.of(TENANT_DISABLE, row["name"])
        if self._db.now() > row["expire_time"]:
            raise ServiceException.of(TENANT_EXPIRE, row["name"])
