"""system 模块的定时任务处理器，对应 Java `module/system/job`：TokenCleanJob、DemoJob。"""

from __future__ import annotations

from app.framework.db import Database
from app.framework.job import JobHandler
from app.system.job.demo import DemoJob
from app.system.job.token_clean import TokenCleanJob


def system_handlers(database: Database) -> list[JobHandler]:
    """system 提供给调度器的处理器。"""
    return [TokenCleanJob(database), DemoJob(database)]


__all__ = ["DemoJob", "TokenCleanJob", "system_handlers"]
