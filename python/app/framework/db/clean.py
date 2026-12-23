"""按时间分批物理删除的清理，对应 Java SqlDialectUtils#deleteBatchByLessThan 与各 Service 的 cleanXxx 循环
（OAuth2TokenServiceImpl#cleanAccessToken、cleanRefreshToken，ApiAccessLogServiceImpl#cleanAccessLog，
ApiErrorLogServiceImpl#cleanErrorLog，JobLogServiceImpl#cleanJobLog）。"""

from __future__ import annotations

from datetime import datetime, timedelta, tzinfo

from sqlalchemy import bindparam, text

from app.framework.db.database import Database
from app.framework.db.db_type import ORACLE, POSTGRESQL, SQLSERVER
from app.framework.db.types import LocalDateTime

# Java 的循环上限：`for (int i = 0; i < Short.MAX_VALUE; i++)`
MAX_BATCHES = 32767


def clean_cutoff(now: datetime, zone: tzinfo, exceed_day: int) -> datetime:
    """Java `LocalDateTime.now().minusDays(exceedDay)`：取 now 在 zone 的墙上日期时间，按日历减天数、保留墙上时刻，不再
    经过 zone 的时区规则（夏令时跳过的时刻照样保留：Europe/Berlin 2026-03-30 02:30 减 1 天为 2026-03-29 02:30）。
    返回值带 zone 的 tzinfo，写入 datetime 列时按同一时区还原成墙上值。"""
    wall = now.astimezone(zone).replace(tzinfo=None)
    return (wall - timedelta(days=exceed_day)).replace(tzinfo=zone)


async def clean_before(database: Database, table: str, column: str, exceed_day: int, delete_limit: int) -> int:
    """物理删除 `column` 早于 `exceed_day` 天前的行，每批 `delete_limit` 行（各批各自提交，同 Java 没有事务），一批不足
    `delete_limit` 行时结束，最多 `MAX_BATCHES` 批；返回删除的总行数。截止值在开始时算一次，各批相同。

    表名、列名是调用方的常量，不接受外部输入。MySQL 用 `DELETE … LIMIT`，PostgreSQL 没有，改为按主键子查询，Oracle 用
    ROWNUM（同 SqlDialectUtils），SQL Server 用 `DELETE TOP`。不加租户条件：调用的处理器都是 @TenantIgnore。"""
    cutoff = clean_cutoff(database.now(), database.time_zone, exceed_day)
    if database.kind == POSTGRESQL:
        sql = f"DELETE FROM {table} WHERE id IN (SELECT id FROM {table} WHERE {column} < :before LIMIT :batch)"
    elif database.kind == ORACLE:
        sql = f"DELETE FROM {table} WHERE {column} < :before AND ROWNUM <= :batch"
    elif database.kind == SQLSERVER:
        sql = f"DELETE TOP (:batch) FROM {table} WHERE {column} < :before"
    else:
        sql = f"DELETE FROM {table} WHERE {column} < :before LIMIT :batch"
    statement = text(sql).bindparams(bindparam("before", type_=LocalDateTime()))
    total = 0
    for _ in range(MAX_BATCHES):
        async with database.session() as session, session.begin():
            result = await session.execute(statement, {"before": cutoff, "batch": delete_limit})
            deleted = int(getattr(result, "rowcount", 0))
        total += deleted
        if deleted < delete_limit:
            break
    return total
