"""OAuth2 客户端校验，对应 Java OAuth2ClientServiceImpl#validOAuthClientFromCache（登录与刷新只用到存在与启用）。

system_oauth2_client 是 @TenantIgnore 的表。与 Java 的差异：Java 按 oauth_client 缓存客户端，这里每次查库。
"""

from __future__ import annotations

from sqlalchemy import RowMapping, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.db import Database, TooManyResultsError, not_deleted
from app.framework.exception import ServiceException
from app.system.error_code import OAUTH2_CLIENT_DISABLE, OAUTH2_CLIENT_NOT_EXISTS, STATUS_DISABLE
from app.system.models.tables import oauth2_client


class OAuth2ClientService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def valid_oauth_client(self, client_id: str, session: AsyncSession | None = None) -> RowMapping:
        """client_id 只有普通索引：多于一行未删除的同名客户端时按系统异常（Java OAuth2ClientMapper#selectByClientId
        走 MyBatis-Plus selectOne，抛 TooManyResultsException），不任取一行签发。

        session 为调用方的事务时在同一连接上查询（连接池只有一条连接时也不会互相等待）；为 None 时从连接池取。"""
        stmt = (
            select(oauth2_client)
            .where(not_deleted(oauth2_client), oauth2_client.c.client_id == client_id)
            .order_by(oauth2_client.c.id)
            .limit(2)
        )
        if session is not None:
            rows = (await session.execute(stmt)).mappings().all()
        else:
            async with self._db.session() as own:
                rows = (await own.execute(stmt)).mappings().all()
        if len(rows) > 1:
            raise TooManyResultsError("OAuth2 客户端编号对应多条未删除的记录")
        row = rows[0] if rows else None
        if row is None:
            raise ServiceException.of(OAUTH2_CLIENT_NOT_EXISTS)
        if row["status"] == STATUS_DISABLE:
            raise ServiceException.of(OAUTH2_CLIENT_DISABLE)
        return row
