"""OAuth2 客户端校验，对应 Java OAuth2ClientServiceImpl#validOAuthClientFromCache（登录与刷新只用到存在与启用）。

system_oauth2_client 是 @TenantIgnore 的表。与 Java 的差异：Java 按 oauth_client 缓存客户端，这里每次查库。
"""

from __future__ import annotations

from sqlalchemy import RowMapping, select

from app.framework.db import Database, not_deleted
from app.framework.exception import ServiceException
from app.system.error_code import OAUTH2_CLIENT_DISABLE, OAUTH2_CLIENT_NOT_EXISTS, STATUS_DISABLE
from app.system.models.tables import oauth2_client


class OAuth2ClientService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def valid_oauth_client(self, client_id: str) -> RowMapping:
        stmt = (
            select(oauth2_client)
            .where(not_deleted(oauth2_client), oauth2_client.c.client_id == client_id)
            .order_by(oauth2_client.c.id)
            .limit(1)
        )
        async with self._db.session() as session:
            row = (await session.execute(stmt)).mappings().first()
        if row is None:
            raise ServiceException.of(OAUTH2_CLIENT_NOT_EXISTS)
        if row["status"] == STATUS_DISABLE:
            raise ServiceException.of(OAUTH2_CLIENT_DISABLE)
        return row
