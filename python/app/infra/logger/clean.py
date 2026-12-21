"""API 访问日志、错误日志的清理，对应 Java ApiAccessLogServiceImpl#cleanAccessLog、
ApiErrorLogServiceImpl#cleanErrorLog。

物理删除创建时间早于 exceed_day 天前的行，每批 delete_limit 行，一批不足时结束。两张表按租户读写，但清理由
accessLogCleanJob、errorLogCleanJob 触发（@TenantIgnore），跨租户删除。
"""

from __future__ import annotations

from app.framework.db import Database
from app.framework.db.clean import clean_before


async def clean_access_log(database: Database, exceed_day: int, delete_limit: int) -> int:
    return await clean_before(database, "infra_api_access_log", "create_time", exceed_day, delete_limit)


async def clean_error_log(database: Database, exceed_day: int, delete_limit: int) -> int:
    return await clean_before(database, "infra_api_error_log", "create_time", exceed_day, delete_limit)
