"""TokenCleanJob，对应 Java `module/system/job/token/TokenCleanJob` 与 OAuth2TokenServiceImpl#cleanRefreshToken、
cleanAccessToken：物理删除过期超过 14 天的刷新令牌与访问令牌，每批 100 行，忽略租户（@TenantIgnore）。"""

from __future__ import annotations

import logging

from app.framework.db import Database
from app.framework.db.clean import clean_before

logger = logging.getLogger(__name__)

# TokenCleanJob 的常量
RETAIN_DAY = 14
DELETE_LIMIT = 100


async def clean_refresh_token(database: Database, exceed_day: int, delete_limit: int) -> int:
    """OAuth2TokenServiceImpl#cleanRefreshToken：过期时间早于 exceed_day 天前的刷新令牌。"""
    return await clean_before(database, "system_oauth2_refresh_token", "expires_time", exceed_day, delete_limit)


async def clean_access_token(database: Database, exceed_day: int, delete_limit: int) -> int:
    """OAuth2TokenServiceImpl#cleanAccessToken：过期时间早于 exceed_day 天前的访问令牌。"""
    return await clean_before(database, "system_oauth2_access_token", "expires_time", exceed_day, delete_limit)


class TokenCleanJob:
    def __init__(self, database: Database) -> None:
        self._db = database

    @property
    def name(self) -> str:
        return "tokenCleanJob"

    async def execute(self, param: str | None) -> str | None:
        refresh_count = await clean_refresh_token(self._db, RETAIN_DAY, DELETE_LIMIT)
        logger.info("[execute][定时执行清理刷新令牌数量 (%d) 个]", refresh_count)
        access_count = await clean_access_token(self._db, RETAIN_DAY, DELETE_LIMIT)
        logger.info("[execute][定时执行清理访问令牌数量 (%d) 个]", access_count)
        return f"定时执行清理刷新令牌数量 {refresh_count} 个，访问令牌数量 {access_count} 个"
