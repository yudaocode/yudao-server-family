"""framework.job.Scheduler：到点触发、同一处理器串行与跳过、重试与执行序号、手动触发的排队与取消、停止、执行日志的写入与
失败。行为参照 Go 参照 `framework/job/scheduler_test.go` 与 Java JobHandlerInvoker、SchedulerManager。"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from redis.asyncio import Redis
from sqlalchemy.exc import DBAPIError

from app.framework.db import Database
from app.framework.job import (
    JobDefinition,
    NoSuchBeanDefinitionException,
    Scheduler,
    root_cause_message,
)
from app.framework.job.cluster import JobCluster
from app.framework.job.scheduler import HandlerCancelledError
from app.framework.tasks import PostCommitTasks
from app.infra.job.service import JobScheduleError, JobService, _definition_of, not_written

ZONE = ZoneInfo("Asia/Shanghai")
NEVER = "0 0 3 1 1 ? 2099"  # 远期的一次性表达式：只由 schedule_first 的首次触发或手动触发执行


def now_ms() -> int:
    return time.time_ns() // 1_000_000


@dataclass
class LogRow:
    id: int
    job_id: int
    handler_name: str
    handler_param: str | None
    execute_index: int
    begin_time: datetime
    status: int = 0
    result: str | None = None
    end_time: datetime | None = None
    duration: int | None = None


@dataclass
class FakeLogs:
    rows: list[LogRow] = field(default_factory=list)
    fail_create: bool = False
    fail_update: bool = False
    hang_create: bool = False

    async def create_job_log(
        self, job_id: int, begin_time: datetime, handler_name: str, handler_param: str | None, execute_index: int
    ) -> int:
        if self.hang_create:
            await asyncio.sleep(3600)
        if self.fail_create:
            raise RuntimeError("create failed")
        row = LogRow(len(self.rows) + 1, job_id, handler_name, handler_param, execute_index, begin_time)
        self.rows.append(row)
        return row.id

    async def update_job_log_result(
        self, log_id: int, end_time: datetime, duration: int, success: bool, result: str | None
    ) -> None:
        if self.fail_update:
            raise RuntimeError("update failed")
        row = self.rows[log_id - 1]
        row.end_time, row.duration, row.status = end_time, duration, 1 if success else 2
        if result is not None:
            row.result = result


class FuncHandler:
    def __init__(self, name: str, func: Callable[[str | None], Awaitable[str | None]]) -> None:
        self._name = name
        self._func = func
        self.calls: list[str | None] = []

    @property
    def name(self) -> str:
        return self._name

    async def execute(self, param: str | None) -> str | None:
        self.calls.append(param)
        return await self._func(param)


def definition(
    job_id: int = 1,
    handler: str = "h",
    param: str | None = "p",
    cron: str = NEVER,
    retry_count: int = 0,
    retry_interval: int = 0,
) -> JobDefinition:
    return JobDefinition(job_id, handler, param, cron, retry_count, retry_interval)


async def eventually(check: Callable[[], bool], limit: float = 5.0) -> None:
    deadline = time.monotonic() + limit
    while not check():
        assert time.monotonic() < deadline, "等待条件超时"
        await asyncio.sleep(0.005)


def make(handlers: list[FuncHandler], logs: FakeLogs | None = None, **kwargs: float) -> tuple[Scheduler, FakeLogs]:
    logs = logs or FakeLogs()
    return Scheduler(handlers, logs, ZONE, **kwargs), logs


async def ok(_: str | None) -> str | None:
    return "done"


async def test_fire_writes_running_then_result() -> None:
    handler = FuncHandler("h", ok)
    scheduler, logs = make([handler])
    assert scheduler.schedule_first(definition(), now_ms() - 5)  # 已过：立即触发一次
    await eventually(lambda: bool(logs.rows) and logs.rows[0].status == 1)
    row = logs.rows[0]
    assert (row.job_id, row.handler_name, row.handler_param, row.execute_index) == (1, "h", "p", 1)
    assert row.result == "done" and row.end_time is not None and (row.duration or 0) >= 0
    assert handler.calls == ["p"]
    await scheduler.stop()


async def test_none_result_is_not_written() -> None:
    async def nothing(_: str | None) -> str | None:
        return None

    scheduler, logs = make([FuncHandler("h", nothing)])
    scheduler.trigger(definition())
    await eventually(lambda: bool(logs.rows) and logs.rows[0].status == 1)
    assert logs.rows[0].result is None  # updateById 跳过 null，列保持默认
    await scheduler.stop()


async def test_trigger_is_serialized() -> None:
    release = asyncio.Event()
    running = 0
    peak = 0

    async def slow(_: str | None) -> str | None:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await release.wait()
        running -= 1
        return "x"

    handler = FuncHandler("h", slow)
    scheduler, logs = make([handler])
    entry_def = definition()
    scheduler.schedule_first(entry_def, now_ms() - 1)
    await eventually(lambda: running == 1)
    scheduler.trigger(definition(2))  # 同一处理器的另一个任务手动触发：排队
    scheduler.trigger(definition(3))
    await asyncio.sleep(0.05)
    assert [row.job_id for row in logs.rows] == [1]
    assert scheduler.known_ids() == [1, 2, 3] or scheduler.known_ids() == [2, 3]
    release.set()
    await eventually(lambda: len(logs.rows) == 3 and all(r.status == 1 for r in logs.rows))
    assert [row.job_id for row in logs.rows] == [1, 2, 3]  # 先到先得
    assert peak == 1
    await scheduler.stop()


NOON = int(datetime(2030, 1, 1, 12, tzinfo=ZONE).timestamp() * 1000)


class Bench:
    """时钟由用例拨动的任务：处理器每次执行都等 release，经 JobService 按库里的行改状态。"""

    def __init__(self, cron: str, seconds: int) -> None:
        self.now = NOON + seconds * 1000
        self.release = asyncio.Event()
        self.running = self.peak = 0
        self.logs = FakeLogs()
        self.scheduler = Scheduler([FuncHandler("h", self.work)], self.logs, ZONE, now_millis=lambda: self.now)
        clock = lambda: datetime.fromtimestamp(self.now / 1000, ZONE)  # noqa: E731
        database = SimpleNamespace(session=contextlib.nullcontext, now=clock)
        self.service = JobService(cast(Database, database), self.scheduler, PostCommitTasks())
        self.row: dict[Any, Any] = {**dataclasses.asdict(definition(cron=cron)), "status": 1}

    async def work(self, _: str | None) -> str | None:
        self.running += 1
        self.peak = max(self.peak, self.running)
        await self.release.wait()
        self.running -= 1
        return "done"

    def at(self, seconds: int) -> None:
        self.now = NOON + seconds * 1000

    def status(self, status: int) -> None:
        self.row["status"] = status
        self.service._apply(self.row, schedule_unknown=True)

    async def turns(self) -> None:
        """让出足够多轮事件循环。时钟由用例拨动，没有真实的等待，按轮次而不是时长等，不受主机负载影响。"""
        for _ in range(200):
            await asyncio.sleep(0)

    async def settle(self) -> int:
        """处理器放行后不再有新的执行时，已执行的次数。"""
        count = -1
        while count != len(self.logs.rows):
            count = len(self.logs.rows)
            await self.turns()
        return count


@pytest.mark.parametrize(
    ("behind", "total", "following"),
    [
        (25, 2, 40),  # 等待期间错过一次：补一次
        (45, 3, 60),  # 错过两次：逐次补
        (85, 2, 100),  # 落后超过 60 秒（计划在第 20 秒）：只补一次，从当前时刻起算
    ],
)
async def test_busy_handler_catches_up_missed_fires(behind: int, total: int, following: int) -> None:
    """上一轮未结束时到点：不并行、不丢弃，结束后按 Quartz 的规则补。"""
    bench = Bench("0/20 * * * * ?", 25)
    assert bench.scheduler.schedule_first(definition(cron="0/20 * * * * ?"), NOON)
    await eventually(lambda: bench.running == 1)
    await bench.turns()
    bench.at(behind)
    assert len(bench.logs.rows) == 1
    bench.release.set()
    assert await bench.settle() == total and bench.peak == 1
    assert bench.scheduler._entries[1].planned == NOON + following * 1000
    await bench.scheduler.stop()


async def test_first_fire_includes_current_second() -> None:
    """Quartz 的开始时间去掉毫秒：加入调度时所在的这一秒也触发、立即执行，上一秒的不再触发。"""
    once = "20 0 12 1 1 ? 2030"
    bench = Bench(once, 20)
    bench.now += 433
    bench.release.set()
    assert bench.service._plan_first(once).first == NOON + 20_000
    assert bench.scheduler.schedule(definition(cron=once))
    assert await bench.settle() == 1 and not bench.scheduler.scheduled_ids()
    bench.at(21)
    with pytest.raises(JobScheduleError):
        bench.service._plan_first(once)
    assert not bench.scheduler.schedule(definition(cron=once))
    await bench.scheduler.stop()


async def test_pause_while_busy_keeps_missed_fire_until_resume() -> None:
    bench = Bench("0/20 * * * * ?", 25)
    assert bench.scheduler.schedule_first(definition(cron="0/20 * * * * ?"), NOON)
    await eventually(lambda: bench.running == 1)
    await bench.turns()
    bench.status(2)
    bench.release.set()
    assert await bench.settle() == 1  # 暂停：执行中的跑完，不再触发
    bench.status(1)
    assert await bench.settle() == 2 and bench.peak == 1
    await bench.scheduler.stop()


async def test_remove_while_busy_drops_missed_fire() -> None:
    bench = Bench("0/20 * * * * ?", 25)
    assert bench.scheduler.schedule_first(definition(cron="0/20 * * * * ?"), NOON)
    await eventually(lambda: bench.running == 1)
    await bench.turns()
    bench.scheduler.remove(1)
    bench.release.set()
    assert await bench.settle() == 1
    bench.status(1)  # 编号重新出现（直接改库恢复）时从当前时刻起算
    assert await bench.settle() == 1
    await bench.scheduler.stop()


@pytest.mark.parametrize("resumed", [10, 3600])
async def test_resume_fires_once_for_time_passed_while_paused(resumed: int) -> None:
    bench = Bench("0 0 12 1 1 ? 2030", -30)
    bench.release.set()
    bench.status(1)
    bench.status(2)
    bench.status(2)  # 重复对齐不丢计划时刻
    bench.at(resumed)
    assert await bench.settle() == 0
    bench.status(1)
    assert await bench.settle() == 1
    assert bench.scheduler.scheduled_ids() == []
    await bench.scheduler.stop()


@pytest.mark.parametrize("registered", [True, False])
@pytest.mark.parametrize(("synced", "total"), [(-10, 1), (10, 0)])
async def test_sync_replans_paused_job(
    synced: int, total: int, registered: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """「同步」同 Java 删除后重新加入再暂停：恢复时只补同步之后错过的。处理器没有登记的任务同样重算，到点写失败
    日志。"""
    bench = Bench("0 0 12 1 1 ?", -30)
    if not registered:
        bench.scheduler._handlers.clear()
    bench.release.set()
    bench.status(1)
    bench.status(2)
    bench.at(synced)
    monkeypatch.setattr("app.infra.job.service.repository.select_all", AsyncMock(return_value=[bench.row]))
    await bench.service.sync_job()
    assert bench.scheduler.scheduled_ids() == []
    bench.at(20)
    bench.status(1)
    assert await bench.settle() == total
    await bench.scheduler.stop()


class SyncRedis:
    """只存「同步」标记的替身。"""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    async def set(self, key: str, value: str) -> None:
        self.data[key] = value

    async def get(self, key: str) -> str | None:
        return self.data.get(key)


async def test_sync_is_followed_after_redis_data_loss(monkeypatch: pytest.MonkeyPatch) -> None:
    """Redis 数据清空前后各「同步」一次，另一个实例两次都跟上。"""
    redis = SyncRedis()
    nodes = [Bench("0 0 12 1 1 ?", -30) for _ in range(2)]
    row = {**nodes[0].row, "status": 2}
    monkeypatch.setattr("app.infra.job.service.repository.select_all", AsyncMock(return_value=[row]))
    for node in nodes:
        node.scheduler.cluster = JobCluster(cast(Redis, redis), unchanged, node.service.refresh)
    synced, other = nodes
    await synced.service.sync_job()
    await other.service.refresh()
    assert other.scheduler._paused[1].planned == NOON
    redis.data.clear()
    await other.service.refresh()
    for node in nodes:
        node.at(10)
    await synced.service.sync_job()
    await other.service.refresh()
    assert other.scheduler._paused[1].planned > NOON
    for node in nodes:
        await node.scheduler.stop()


@pytest.mark.parametrize("by_status", [False, True])
async def test_sync_on_other_instance_replans_paused_job(monkeypatch: pytest.MonkeyPatch, by_status: bool) -> None:
    """两个实例都留着暂停前的计划时刻，其中一个点「同步」：另一个经每秒的刷新或直接恢复任务时，都不再补同步之前错过
    的触发；没有新的同步时留下的计划时刻不动。"""
    nodes = [Bench("0 0 12 1 1 ?", -30) for _ in range(2)]
    redis = cast(Redis, SyncRedis())
    row = nodes[0].row
    monkeypatch.setattr("app.infra.job.service.repository.select_all", AsyncMock(return_value=[row]))
    for node in nodes:
        node.row = row
        node.release.set()
        node.scheduler.cluster = JobCluster(redis, unchanged, node.service.refresh)
        node.status(1)
        node.status(2)
        node.at(10)
    synced, other = nodes
    await other.service.refresh()
    assert other.scheduler._paused[1].planned == NOON
    await synced.service.sync_job()
    if by_status:
        monkeypatch.setattr("app.infra.job.service.repository.select_by_id", AsyncMock(return_value=row))
        monkeypatch.setattr("app.infra.job.service.repository.update_by_id", AsyncMock())
        session = SimpleNamespace(begin=contextlib.nullcontext)
        monkeypatch.setattr(other.service._db, "session", lambda: contextlib.nullcontext(session))
        await other.service.update_job_status(None, 1, 1)
    else:
        row["status"] = 1
        await other.service.refresh()
    planned = [other.scheduler._entries[1].planned, synced.scheduler._paused[1].planned]
    assert planned == [int(datetime(2031, 1, 1, 12, tzinfo=ZONE).timestamp() * 1000)] * 2
    for node in nodes:
        await node.scheduler.stop()


async def test_retry_with_execute_index_and_interval() -> None:
    attempts = 0
    times: list[float] = []

    async def flaky(_: str | None) -> str | None:
        nonlocal attempts
        attempts += 1
        times.append(time.monotonic())
        if attempts < 3:
            raise ValueError(f"fail {attempts}")
        return "ok"

    scheduler, logs = make([FuncHandler("h", flaky)])
    scheduler.schedule_first(definition(retry_count=3, retry_interval=60), now_ms() - 1)
    await eventually(lambda: len(logs.rows) == 3 and logs.rows[2].status == 1)
    assert [row.execute_index for row in logs.rows] == [1, 2, 3]
    assert [row.status for row in logs.rows] == [2, 2, 1]
    assert logs.rows[0].result == "ValueError: fail 1" and logs.rows[2].result == "ok"
    assert times[1] - times[0] >= 0.055 and times[2] - times[1] >= 0.055
    await scheduler.stop()


async def test_retry_stops_at_retry_count() -> None:
    async def boom(_: str | None) -> str | None:
        raise RuntimeError("boom")

    scheduler, logs = make([FuncHandler("h", boom)])
    scheduler.schedule_first(definition(retry_count=2), now_ms() - 1)
    await eventually(lambda: len(logs.rows) == 3 and logs.rows[2].end_time is not None)
    await asyncio.sleep(0.05)
    assert [row.execute_index for row in logs.rows] == [1, 2, 3]
    await scheduler.stop()


async def test_manual_trigger_does_not_retry() -> None:
    async def boom(_: str | None) -> str | None:
        raise RuntimeError("boom")

    scheduler, logs = make([FuncHandler("h", boom)])
    scheduler.trigger(definition(retry_count=3, retry_interval=10))
    await eventually(lambda: bool(logs.rows) and logs.rows[0].status == 2)
    await asyncio.sleep(0.1)
    assert [(row.execute_index, row.status) for row in logs.rows] == [(1, 2)]
    await scheduler.stop()


async def test_unknown_handler_message_and_status() -> None:
    scheduler, logs = make([])
    scheduler.trigger(definition(handler="e2eNoSuch"))
    await eventually(lambda: bool(logs.rows) and logs.rows[0].status == 2)
    assert logs.rows[0].result == "NoSuchBeanDefinitionException: No bean named 'e2eNoSuch' available"
    await scheduler.stop()


async def test_remove_cancels_queued_trigger_but_not_other_jobs() -> None:
    release = asyncio.Event()

    async def hold(_: str | None) -> str | None:
        await release.wait()
        return "x"

    scheduler, logs = make([FuncHandler("h", hold)])
    scheduler.trigger(definition(1))
    await eventually(lambda: len(logs.rows) == 1)
    scheduler.trigger(definition(2))
    scheduler.trigger(definition(3))
    assert scheduler.known_ids() == [2, 3]
    scheduler.remove(2)
    assert scheduler.known_ids() == [3]
    release.set()
    await eventually(lambda: len(logs.rows) == 2 and logs.rows[1].status == 1)
    await asyncio.sleep(0.05)
    assert [row.job_id for row in logs.rows] == [1, 3]
    await scheduler.stop()


async def test_unschedule_keeps_queued_trigger() -> None:
    release = asyncio.Event()

    async def hold(_: str | None) -> str | None:
        await release.wait()
        return "x"

    scheduler, logs = make([FuncHandler("h", hold)])
    scheduler.trigger(definition(1))
    await eventually(lambda: len(logs.rows) == 1)
    scheduler.trigger(definition(2))
    scheduler.unschedule(2)  # 暂停不取消排队
    release.set()
    await eventually(lambda: len(logs.rows) == 2 and logs.rows[1].status == 1)
    await scheduler.stop()


async def test_timer_fires_every_second_and_unschedule_stops_it() -> None:
    handler = FuncHandler("h", ok)
    scheduler, logs = make([handler])
    assert scheduler.schedule(definition(cron="* * * * * ?"))
    assert scheduler.scheduled_ids() == [1]
    await eventually(lambda: len(logs.rows) >= 2 and logs.rows[1].status == 1, limit=6)
    scheduler.unschedule(1)
    await asyncio.sleep(0.05)
    settled = len(logs.rows)
    await asyncio.sleep(1.3)
    assert len(logs.rows) == settled
    assert scheduler.scheduled_ids() == []
    await scheduler.stop()


async def test_schedule_rejects_bad_or_exhausted_cron_and_drops_old_entry() -> None:
    scheduler, _ = make([FuncHandler("h", ok)])
    assert scheduler.schedule(definition(cron=NEVER))
    assert scheduler.schedule(definition(cron="bad cron")) is False
    assert scheduler.scheduled_ids() == []  # 旧调度随之停止
    assert scheduler.schedule(definition(cron="0 0 0 1 1 ? 2000")) is False  # 不再触发
    assert scheduler.scheduled_ids() == []
    await scheduler.stop()


async def test_exhausted_cron_retires_after_last_fire_and_keeps_replacement() -> None:
    scheduler, logs = make([FuncHandler("h", ok)])
    # 首次触发已过、之后没有触发（2000 年）：立即触发一次，自然耗尽后移出调度
    assert scheduler.schedule_first(definition(cron="0 0 0 1 1 ? 2000"), now_ms() - 1)
    await eventually(lambda: bool(logs.rows) and logs.rows[0].status == 1)
    await eventually(lambda: scheduler.scheduled_ids() == [])
    assert len(logs.rows) == 1
    # 被替换的 entry 不受旧计时耗尽的影响
    scheduler.schedule_first(definition(cron="0 0 0 1 1 ? 2000"), now_ms() + 60_000)
    assert scheduler.schedule(definition(cron=NEVER))
    await asyncio.sleep(0.05)
    assert scheduler.scheduled_ids() == [1]
    await scheduler.stop()


async def test_replaced_entry_does_not_fire() -> None:
    handler = FuncHandler("h", ok)
    scheduler, logs = make([handler])
    scheduler.schedule_first(definition(cron=NEVER), now_ms() + 150)
    scheduler.schedule(definition(cron=NEVER))  # 替换：旧的 150ms 后的首次触发作废
    await asyncio.sleep(0.4)
    assert logs.rows == []
    await scheduler.stop()


async def test_create_log_failure_skips_handler_and_counts_as_failure() -> None:
    handler = FuncHandler("h", ok)
    scheduler, logs = make([handler], FakeLogs(fail_create=True))
    scheduler.schedule_first(definition(retry_count=1), now_ms() - 1)
    await asyncio.sleep(0.15)
    assert handler.calls == []  # 写日志失败时不执行处理器
    assert logs.rows == []
    await scheduler.stop()


async def test_update_failure_is_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    handler = FuncHandler("h", ok)
    scheduler, logs = make([handler], FakeLogs(fail_update=True))
    scheduler.trigger(definition())
    await eventually(lambda: bool(handler.calls))
    await asyncio.sleep(0.05)
    assert logs.rows[0].status == 0  # 停在运行中
    assert "记录定时任务执行日志失败" in caplog.text
    await scheduler.stop()


async def test_create_log_is_time_bounded() -> None:
    handler = FuncHandler("h", ok)
    scheduler, _ = make([handler], FakeLogs(hang_create=True), log_write_timeout=0.05)
    scheduler.trigger(definition())
    await asyncio.sleep(0.2)
    assert handler.calls == []
    assert await scheduler.stop(0.5) is True


async def test_standby_stops_firing_cancels_queued_and_ends_retry_wait() -> None:
    release = asyncio.Event()

    async def hold(_: str | None) -> str | None:
        await release.wait()
        raise RuntimeError("late failure")

    handler = FuncHandler("h", hold)
    scheduler, logs = make([handler])
    scheduler.schedule_first(definition(retry_count=3, retry_interval=60_000), now_ms() - 1)
    await eventually(lambda: len(logs.rows) == 1)
    scheduler.trigger(definition(2))  # 排队
    scheduler.standby()
    assert scheduler.scheduled_ids() == [] and scheduler.known_ids() == []
    assert scheduler.schedule(definition(3, cron=NEVER)) is False  # 停止后不再登记
    scheduler.trigger(definition(4))  # 停止后什么也不做
    release.set()
    assert await scheduler.stop(1) is True
    # 旧执行收尾（写失败结果），之后不重试、排队的不执行
    assert [(row.job_id, row.execute_index, row.status) for row in logs.rows] == [(1, 1, 2)]


async def test_stop_cancels_handler_after_deadline_and_still_writes_result() -> None:
    started = asyncio.Event()

    async def forever(_: str | None) -> str | None:
        started.set()
        await asyncio.sleep(3600)
        return None

    scheduler, logs = make([FuncHandler("h", forever)], stop_grace=1.0)
    scheduler.trigger(definition())
    await started.wait()
    began = time.monotonic()
    assert await scheduler.stop(0.05) is False
    assert time.monotonic() - began < 1.0
    # 处理器被取消、结果照常写入（不留在运行中）
    assert logs.rows[0].status == 2 and logs.rows[0].end_time is not None
    assert logs.rows[0].result == f"HandlerCancelledError: {HandlerCancelledError()}"


async def test_stop_grace_is_bounded_for_unresponsive_handler() -> None:
    started, released = asyncio.Event(), asyncio.Event()

    async def stubborn(_: str | None) -> str | None:
        started.set()
        while True:
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                if released.is_set():
                    raise
                # 断言结束前不响应取消
                continue

    scheduler, logs = make([FuncHandler("h", stubborn)], stop_grace=0.1)
    scheduler.trigger(definition())
    await started.wait()
    began = time.monotonic()
    assert await scheduler.stop(0.05) is False
    assert time.monotonic() - began < 1.0
    assert logs.rows[0].status == 0  # 不再等待，日志停在运行中
    # 放开处理器：否则事件循环关闭时取消不掉这个任务，整个用例进程挂住
    released.set()


async def test_logs_are_closed_after_stop() -> None:
    scheduler, logs = make([FuncHandler("h", ok)])
    assert await scheduler.stop() is True
    with pytest.raises(Exception, match="不再写执行日志"):
        await scheduler._write_log(logs.create_job_log(1, datetime.now(ZONE), "h", None, 1))


def test_root_cause_message_follows_cause_chain() -> None:
    try:
        try:
            raise OSError("disk full")
        except OSError as inner:
            raise RuntimeError("wrapper") from inner
    except RuntimeError as error:
        assert root_cause_message(error) == "OSError: disk full"
    assert root_cause_message(ValueError("x")) == "ValueError: x"
    # hutool ExceptionUtil#getMessage 的「{}: {}」格式，摘要为空时冒号后仍有空格（同 API 错误日志的根因投影）
    assert root_cause_message(KeyError()) == "KeyError: "


def test_root_cause_message_masks_sensitive_values() -> None:
    message = root_cause_message(RuntimeError("connect failed password=hunter2 to mysql://u:pw@db/x"))
    assert "hunter2" not in message and "pw@" not in message and message.startswith("RuntimeError: ")


def test_no_such_bean_message_is_exact_and_not_masked() -> None:
    error = NoSuchBeanDefinitionException("e2eMissing1a2b")
    assert root_cause_message(error) == "NoSuchBeanDefinitionException: No bean named 'e2eMissing1a2b' available"


class FakeRedis:
    """按 Redis 时钟回答认领，时钟比本机慢 slow 秒；claims、owned 依次给出认领与续租的应答，用完后按时钟认领、续租
    成功。"""

    def __init__(
        self, slow: float = 0, claims: Iterable[list[object] | Exception] = (), owned: Iterable[int | Exception] = ()
    ) -> None:
        self.slow = slow
        self.claims = list(claims)
        self.owned = list(owned)
        self.claimed: list[tuple[str, float]] = []
        self.actions: list[str] = []

    async def eval(self, script: str, keys: int, *args: object) -> object:
        reply: object
        if keys == 1:
            self.actions.append(str(args[2]))
            reply = self.owned.pop(0) if self.owned and args[2] != "release" else 1
        else:
            now = time.time()
            at = str(args[keys])
            self.claimed.append((at, now))
            if self.claims:
                reply = self.claims.pop(0)
            else:
                wait = int(at) * 1000 - int((now - self.slow) * 1000)
                reply = ["early", wait] if wait > 0 else ["ok", 0]
        if isinstance(reply, Exception):
            raise reply
        return reply


async def unchanged(job: JobDefinition, _: int | None) -> JobDefinition:
    """库里的定义没有变化。"""
    return job


def cluster_of(redis: FakeRedis) -> JobCluster:
    return JobCluster(cast(Redis, redis), unchanged, AsyncMock())


@pytest.mark.parametrize("deleted", [False, True])
async def test_cluster_runs_definition_from_recheck(deleted: bool) -> None:
    """取得租约后按复核得到的定义执行；定义有变化时通知同步，不应执行时只释放锁。"""
    redis = FakeRedis(claims=[["ok", 0]])
    handler = FuncHandler("h", ok)
    scheduler, logs = make([handler])
    latest = None if deleted else dataclasses.replace(definition(), handler_param="new")
    cluster = JobCluster(cast(Redis, redis), AsyncMock(return_value=latest), AsyncMock())
    await scheduler._run_cluster(cluster, definition(), 123000)
    assert handler.calls == ([] if deleted else ["new"]) and len(logs.rows) == len(handler.calls)
    assert cluster.wake.is_set() and redis.actions == ["release"]


@pytest.mark.parametrize(
    ("changed", "planned", "manual"),
    [
        ({}, "same", "same"),
        ({"handler_param": "new", "retry_count": 3}, "latest", "same"),
        ({"cron_expression": "* * * * * ?"}, "latest", "same"),
        ({"cron_expression": "0 0 0 1 1 ?"}, None, "same"),
        ({"handler_name": "other"}, None, "same"),
        ({"status": 2}, None, "same"),
        (None, None, None),
    ],
)
async def test_job_recheck(changed: dict[str, object] | None, planned: str | None, manual: str | None) -> None:
    """到点触发按最新的定义执行，暂停、换了处理器或新表达式此刻不触发时放弃；手动触发按触发时的定义执行，删除后才放弃。"""
    job, at = definition(), 123000
    row = None if changed is None else {**dataclasses.asdict(job), "status": 1, **changed}
    service = JobService(cast(Database, None), make([])[0], PostCommitTasks())
    service.get_job = AsyncMock(return_value=row)
    want = {None: None, "same": job, "latest": row and _definition_of(row)}
    assert await service.current(job, at) == want[planned]
    assert await service.current(job, None) == want[manual]


class _DriverError(Exception):
    """数据库驱动的异常：PostgreSQL、SQL Server 的驱动带 sqlstate。"""

    def __init__(self, *args: object, sqlstate: str | None = None) -> None:
        super().__init__(*args)
        self.sqlstate = sqlstate


@pytest.mark.parametrize(
    ("original", "expected"),
    [
        (_DriverError(1062, "Duplicate entry"), True),
        (_DriverError(2013, "Lost connection"), False),
        (_DriverError("Driver Error", sqlstate="23000"), True),
        (_DriverError("Driver Error", sqlstate="08S01"), False),
        (_DriverError("Driver Error"), False),
        # python-oracledb：ORA-00001 唯一键冲突、ORA-03113 连接中断、DPY-4011 驱动报的断线
        (_DriverError(SimpleNamespace(code=1, isrecoverable=False)), True),
        (_DriverError(SimpleNamespace(code=3113, isrecoverable=True)), False),
        (_DriverError(SimpleNamespace(code=0, isrecoverable=True)), False),
        (_DriverError(), False),
    ],
)
def test_not_written(original: Exception, expected: bool) -> None:
    """数据库明确拒绝的写入不必重读对齐；断线等不能确定是否已提交。"""
    assert not_written(DBAPIError("INSERT", {}, original)) is expected
    assert not not_written(DBAPIError("INSERT", {}, original, connection_invalidated=True))


@pytest.mark.parametrize("slow", [0.3, 1.5])
async def test_cluster_waits_for_redis_clock(slow: float) -> None:
    """本机比 Redis 快：等到 Redis 到点后执行一次，计划时刻不变。"""
    redis = FakeRedis(slow)
    handler = FuncHandler("h", ok)
    scheduler, logs = make([handler])
    planned = int(time.time()) + 1
    await asyncio.sleep(planned - time.time())  # 本机刚到点
    await scheduler._run_cluster(cluster_of(redis), definition(), planned * 1000)
    assert [row.status for row in logs.rows] == [1] and handler.calls == ["p"]
    assert {at for at, _ in redis.claimed} == {str(planned)}
    assert redis.claimed[-1][1] - slow >= planned - 0.005
    assert 2 <= len(redis.claimed) <= 4  # 按 Redis 给的时长等待，不忙等
    assert redis.actions == ["release"]


async def test_cluster_drops_trigger_outside_window(caplog: pytest.LogCaptureFixture) -> None:
    redis = FakeRedis(claims=[["early", 60_000]])
    scheduler, logs = make([FuncHandler("h", ok)])
    await asyncio.wait_for(scheduler._run_cluster(cluster_of(redis), definition(), 123000), 1)
    assert not logs.rows and len(redis.claimed) == 1 and not redis.actions
    assert "放弃本次触发" in caplog.text


async def test_cluster_waits_for_busy_handler() -> None:
    redis = FakeRedis(claims=[["busy", 0], ["busy", 0], ["ok", 0]])
    scheduler, logs = make([FuncHandler("h", ok)])
    await scheduler._run_cluster(cluster_of(redis), definition(), 123000)
    assert [row.status for row in logs.rows] == [1]
    assert [at for at, _ in redis.claimed] == ["123"] * 3 and redis.actions == ["release"]


async def test_cluster_stops_claiming_after_pause() -> None:
    redis = FakeRedis(claims=[["busy", 0]] * 100)
    scheduler, logs = make([FuncHandler("h", ok)])
    scheduler.cluster = cluster_of(redis)
    assert scheduler.schedule_first(definition(), now_ms() - 1)
    await eventually(lambda: len(redis.claimed) == 2)
    scheduler.unschedule(1)
    await asyncio.sleep(0.5)
    assert len(redis.claimed) <= 3 and not logs.rows
    await scheduler.stop()


@pytest.mark.parametrize(
    ("status", "offset", "following"), [("duplicate", 40_000, 60), ("ok", 70_000, 80), ("ok", 0, 20)]
)
async def test_cluster_plans_next_from_claimed_time(status: str, offset: int, following: int) -> None:
    """下一次触发从 Redis 给出的起点算：其他实例已执行到更晚的计划，或落后过多只补一次。"""
    redis = FakeRedis(claims=[[status, offset]])
    logs = FakeLogs()
    scheduler = Scheduler([FuncHandler("h", ok)], logs, ZONE, now_millis=lambda: NOON)
    scheduler.cluster = cluster_of(redis)
    assert scheduler.schedule_first(definition(cron="0/20 * * * * ?"), NOON)
    await eventually(lambda: scheduler._entries[1].planned != NOON)
    assert scheduler._entries[1].planned == NOON + following * 1000
    await asyncio.sleep(0.05)
    assert len(logs.rows) == int(status == "ok")
    await scheduler.stop()


async def test_cluster_skips_claimed_trigger() -> None:
    redis = FakeRedis(claims=[["duplicate", 0]])
    scheduler, logs = make([FuncHandler("h", ok)])
    await scheduler._run_cluster(cluster_of(redis), definition(), 123000)
    assert not logs.rows and len(redis.claimed) == 1 and not redis.actions


async def test_cluster_early_wait_ends_on_stop() -> None:
    redis = FakeRedis(claims=[["early", 4_000]])
    scheduler, logs = make([FuncHandler("h", ok)])
    run = asyncio.create_task(scheduler._run_cluster(cluster_of(redis), definition(), 123000))
    await eventually(lambda: bool(redis.claimed))
    scheduler.standby()
    await asyncio.wait_for(run, 1)
    assert not logs.rows and len(redis.claimed) == 1


async def test_cluster_retries_claim_after_redis_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.framework.job.scheduler.CLAIM_RETRY_SECONDS", 0.01)
    redis = FakeRedis(claims=[ConnectionError(), ConnectionError(), ["ok", 0]])
    scheduler, logs = make([FuncHandler("h", ok)])
    await scheduler._run_cluster(cluster_of(redis), definition(), 123000)
    assert [row.status for row in logs.rows] == [1]
    assert [at for at, _ in redis.claimed] == ["123"] * 3 and redis.actions == ["release"]


async def test_cluster_keeps_plan_until_redis_recovers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Redis 中断再久也留着本次计划，恢复后补上一次；间隔逐次拉长到上限，不忙等。"""
    monkeypatch.setattr("app.framework.job.scheduler.CLAIM_RETRY_SECONDS", 0.02)
    monkeypatch.setattr("app.framework.job.scheduler.CLAIM_RETRY_MAX", 0.05)
    redis = FakeRedis(claims=[ConnectionError()] * 8 + [["ok", 70_000]])
    scheduler, logs = make([FuncHandler("h", ok)])
    claimed: asyncio.Future[int] = asyncio.get_running_loop().create_future()
    await scheduler._run_cluster(cluster_of(redis), definition(), 123000, claimed)
    assert [row.status for row in logs.rows] == [1] and claimed.result() == 193000
    assert [at for at, _ in redis.claimed] == ["123"] * 9 and redis.actions == ["release"]
    assert redis.claimed[-1][1] - redis.claimed[0][1] >= 0.3  # 0.02 + 0.04 + 0.05 × 6


@pytest.mark.parametrize("stop", [False, True])
async def test_cluster_outage_wait_ends_on_pause_or_stop(stop: bool) -> None:
    """中断期间暂停任务或停机：立即结束等待，应答可能丢失，尽力释放一次；暂停时计划时刻留给恢复之后。"""
    redis = FakeRedis(claims=[ConnectionError()] * 100)
    scheduler, logs = make([FuncHandler("h", ok)])
    scheduler.cluster = cluster_of(redis)
    planned = now_ms() - 1
    assert scheduler.schedule_first(definition(), planned)
    await eventually(lambda: len(redis.claimed) == 2)  # 接着等 2 秒
    began = time.monotonic()
    if stop:
        assert await scheduler.stop()
    else:
        scheduler.unschedule(1)
        assert scheduler._paused[1].planned == planned
        await eventually(lambda: not scheduler._running)
    assert time.monotonic() - began < 1.5
    assert len(redis.claimed) == 2 and redis.actions == ["release"] and not logs.rows
    await scheduler.stop()


async def test_cluster_manual_trigger_survives_redis_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.framework.job.scheduler.CLAIM_RETRY_SECONDS", 0.01)
    redis = FakeRedis(claims=[ConnectionError(), ["busy", 0], ["ok", 0]])
    scheduler, logs = make([FuncHandler("h", ok)])
    scheduler.cluster = cluster_of(redis)
    scheduler.trigger(definition())
    await eventually(lambda: bool(logs.rows) and logs.rows[0].status == 1)
    assert [at for at, _ in redis.claimed] == ["manual"] * 3
    await scheduler.stop()


async def test_cluster_manual_trigger_records_failure_when_redis_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.framework.job.scheduler.CLAIM_RETRY_SECONDS", 0.01)
    redis = FakeRedis(claims=[ConnectionError(), ConnectionError(), ConnectionError()])
    handler = FuncHandler("h", ok)
    scheduler, logs = make([handler])
    scheduler.cluster = cluster_of(redis)
    scheduler.trigger(definition())
    await eventually(lambda: not scheduler._running)  # 先写日志再释放，等整个执行结束
    assert [row.status for row in logs.rows] == [2]
    assert logs.rows[0].result == "RuntimeError: Redis 不可用，未取得集群执行锁"
    assert not handler.calls and redis.actions == ["release"]  # 没有执行，放弃时尽力释放
    await scheduler.stop()


async def run_with_lease(
    monkeypatch: pytest.MonkeyPatch, owned: Iterable[int | Exception], seconds: float
) -> tuple[LogRow, float, FakeRedis]:
    """租期 1.5 秒（每 0.5 秒续租，确认后 1.25 秒内有效），执行一个 seconds 秒的处理器。"""
    monkeypatch.setattr("app.framework.job.cluster.LEASE_MS", 1500)

    async def work(_: str | None) -> str | None:
        await asyncio.sleep(seconds)
        return "done"

    redis = FakeRedis(claims=[["ok", 0]], owned=owned)
    scheduler, logs = make([FuncHandler("h", work)])
    began = time.monotonic()
    await scheduler._run_cluster(cluster_of(redis), definition(), 123000)
    return logs.rows[0], time.monotonic() - began, redis


async def test_renew_error_within_lease_keeps_running(monkeypatch: pytest.MonkeyPatch) -> None:
    row, _, redis = await run_with_lease(monkeypatch, [ConnectionError()], 0.9)
    assert (row.status, row.result) == (1, "done")
    assert redis.actions[:2] == ["1500", "1500"] and redis.actions[-1] == "release"


async def test_renew_errors_until_deadline_cancel_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    row, elapsed, redis = await run_with_lease(monkeypatch, [ConnectionError() for _ in range(100)], 30)
    assert row.status == 2 and (row.result or "").startswith("RuntimeError: ")
    assert 1.0 < elapsed < 10  # 租期内重试，到期前取消处理器
    assert "release" not in redis.actions  # 不能假定仍持锁


async def test_replaced_token_cancels_handler_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    row, _, redis = await run_with_lease(monkeypatch, [0], 30)
    assert row.status == 2
    assert redis.actions == ["1500"]


async def test_rejected_definition_is_remembered_until_replaced() -> None:
    scheduler, _ = make([FuncHandler("h", ok)])
    bad = definition(cron="0 0 0 1 1 ? 2000")
    assert scheduler.schedule(bad) is False
    assert scheduler.rejected(bad) and not scheduler.rejected(definition())
    assert scheduler.schedule(definition())
    assert not scheduler.rejected(bad)
    await scheduler.stop()
