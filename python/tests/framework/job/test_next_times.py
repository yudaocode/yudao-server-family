"""JobService#get_job_next_times 与 Java CronUtils 的 count 边界。"""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from app.framework.tasks import PostCommitTasks
from app.infra.job.service import JobNextTimesError, JobService


@pytest.mark.parametrize("count", [10_000, 10_001])
async def test_next_times_has_no_positive_cap(count: int) -> None:
    service = JobService(
        SimpleNamespace(now=lambda: datetime(2026, 12, 15, tzinfo=ZoneInfo("Asia/Shanghai"))),
        SimpleNamespace(zone=ZoneInfo("Asia/Shanghai")),
        PostCommitTasks(),
    )
    service.get_job = AsyncMock(return_value={"cron_expression": "0/1 * * * * ?"})

    times = await service.get_job_next_times(1, count)

    assert len(times) == count


async def test_next_times_rejects_negative_count() -> None:
    service = JobService(
        SimpleNamespace(now=lambda: datetime(2026, 12, 15, tzinfo=ZoneInfo("Asia/Shanghai"))),
        SimpleNamespace(zone=ZoneInfo("Asia/Shanghai")),
        PostCommitTasks(),
    )
    service.get_job = AsyncMock(return_value={"cron_expression": "0/1 * * * * ?"})

    with pytest.raises(JobNextTimesError, match="Illegal Capacity: -1"):
        await service.get_job_next_times(1, -1)
