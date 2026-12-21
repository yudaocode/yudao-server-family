"""infra 自带的三个清理任务：jobLogCleanJob、accessLogCleanJob、errorLogCleanJob，对应 Java JobLogCleanJob、
AccessLogCleanJob、ErrorLogCleanJob（9be291b8）。三个处理器都标注 @TenantIgnore，清理跨租户。"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from app.framework.job import JobHandler

logger = logging.getLogger(__name__)

# 清理的保留天数与每批删除条数（三个 Job 的常量）
CLEAN_RETAIN_DAY = 14
CLEAN_DELETE_LIMIT = 100

type Cleaner = Callable[[int, int], Awaitable[int]]


class CleanHandler:
    """清理类处理器：执行时调用 `clean(保留天数, 每批条数)`，结果文案照 Java 的 String.format。"""

    def __init__(self, name: str, label: str, clean: Cleaner) -> None:
        self._name = name
        self._label = label
        self._clean = clean

    @property
    def name(self) -> str:
        return self._name

    async def execute(self, param: str | None) -> str | None:
        count = await self._clean(CLEAN_RETAIN_DAY, CLEAN_DELETE_LIMIT)
        logger.info("[execute][定时执行清理%s数量 (%d) 个]", self._label, count)
        return f"定时执行清理{self._label}数量 {count} 个"


def clean_handlers(job_log: Cleaner, access_log: Cleaner, error_log: Cleaner) -> list[JobHandler]:
    """infra 提供给调度器的处理器。"""
    return [
        CleanHandler("jobLogCleanJob", "定时任务日志", job_log),
        CleanHandler("accessLogCleanJob", "访问日志", access_log),
        CleanHandler("errorLogCleanJob", "错误日志", error_log),
    ]
