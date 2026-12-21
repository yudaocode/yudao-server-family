"""DemoJob，对应 Java `module/system/job/DemoJob`（@TenantJob）：逐个租户统计用户数量，结果是「租户编号 → 用户数量：N」
的 JSON 对象，写进执行日志。

租户取全部未删除的（TenantServiceImpl#getTenantIdList，含停用与过期的），用户按租户统计、不套数据权限（调度线程没有登录
用户）。某个租户出错时该租户的值是错误的根因文案；没有租户时返回 None（日志的结果不写）。

与 Java 的差异：各租户按编号升序依次执行（Java parallelStream 并行）；键的顺序按 ConcurrentHashMap 依次放入后的遍历顺序
（`chm.py` 模拟；Java 的桶内顺序取决于并行写入的先后，只有放入顺序相同时才一致）。
"""

from __future__ import annotations

import logging

from sqlalchemy import func, select

from app.framework.db import Database, not_deleted
from app.framework.job import root_cause_message
from app.system.job.chm import concurrent_hash_map_order
from app.system.models.tables import tenant, users

logger = logging.getLogger(__name__)


def json_string(text: str) -> str:
    """Jackson 写字符串：转义引号、反斜杠与控制字符（U+0000–U+001F，十六进制大写），其余原样（含非 ASCII）。"""
    out = ['"']
    for ch in text:
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\f":
            out.append("\\f")
        elif ord(ch) < 0x20:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def render_results(tenant_ids: list[int], results: dict[int, str]) -> str:
    """`JsonUtils.toJsonString(Map<Long, String>)`：键是租户编号的字符串，顺序同 ConcurrentHashMap 的遍历。"""
    items = (f"{json_string(str(tenant_id))}:{json_string(results[tenant_id])}" for tenant_id in tenant_ids)
    return "{" + ",".join(items) + "}"


class DemoJob:
    def __init__(self, database: Database) -> None:
        self._db = database

    @property
    def name(self) -> str:
        return "demoJob"

    async def execute(self, param: str | None) -> str | None:
        async with self._db.session() as session:
            stmt = select(tenant.c.id).where(not_deleted(tenant)).order_by(tenant.c.id)
            tenant_ids = [int(row[0]) for row in await session.execute(stmt)]
        if not tenant_ids:
            return None
        results: dict[int, str] = {}
        for tenant_id in tenant_ids:
            try:
                async with self._db.session() as session:
                    stmt = (
                        select(func.count())
                        .select_from(users)
                        .where(not_deleted(users), users.c.tenant_id == tenant_id)
                    )
                    count = int((await session.execute(stmt)).scalar_one())
            except Exception as error:
                logger.error(
                    "[execute][租户执行 Job 发生异常", extra={"tenantId": tenant_id, "errorType": type(error).__name__}
                )
                results[tenant_id] = root_cause_message(error)
                continue
            results[tenant_id] = f"用户数量：{count}"
        return render_results(concurrent_hash_map_order(tenant_ids), results)
