"""调度器（python/AGENTS.md 第 9 节）：默认本地调度，集群模式由 Redis 认领计划，不读写 qrtz_*。移植 Go 参照
`framework/job/scheduler.go`，以 asyncio 实现，对应 Java SchedulerManager 与 JobHandlerInvoker。

- 每个调度中的任务一个计时协程，按 Cron 算出下一次触发，到点在独立的任务里执行处理器。没有下一次触发（自然耗尽）或计算
  出错时，计时结束并移出调度，已被替换的新 entry 不受影响。停机期间错过的触发不补跑，启动后从下一次有效触发开始。
- 同一处理器同一时刻只执行一次（Java @DisallowConcurrentExecution）：到点时该处理器仍在执行（含重试）则等它结束，手动
  触发同样排队。删除任务（`remove`）时取消它尚未开始的触发，含排队中的手动触发。
- 错过的触发同 Quartz：从计划时刻（不是当前时刻）接着算下一次，等待期间错过的结束后逐次补上；落后超过
  `MISFIRE_SECONDS` 时只补一次，再从当前时刻起算。暂停时留下未触发的计划时刻，恢复后按同一规则补。
- 失败后按重试次数与间隔（毫秒）重试，每次尝试写一条执行日志，execute_index 从 1 递增；手动触发不重试。
- 停止时不再触发、不再开始新的尝试（含已到点、尚未写日志的第一次），等计时与正在执行的处理器结束；到期后取消处理器，
  再至多等 `stop_grace` 让响应取消的处理器写完结果。执行日志的读写不与处理器同生共死：处理器被取消后结果照常写入，
  每次限时 `log_write_timeout`；`stop` 返回时一并取消、之后不再写库（调用方随后关库）。

事件循环是单线程，状态的检查与修改之间没有 await 的地方不需要锁。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import defaultdict, deque
from collections.abc import Callable, Coroutine, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.framework.job.cluster import EARLY_SECONDS, MISFIRE_SECONDS, JobCluster, Lease
from app.framework.job.cron import CronExpression
from app.framework.job.errors import CronEvaluationError, CronParseError
from app.framework.job.handler import (
    JobDefinition,
    JobHandler,
    JobLogWriter,
    NoSuchBeanDefinitionException,
    root_cause_message,
)

logger = logging.getLogger(__name__)

# 每次写执行日志（创建与记结果）的时限（秒）
LOG_WRITE_TIMEOUT = 10.0
# 停止到期、取消处理器之后，再等处理器结束、写完执行日志的时限（秒）
STOP_GRACE = 3.0
# `stop` 等计时与执行中的处理器的默认时限（秒）
STOP_WAIT = 10.0
# 集群中同一处理器仍在执行时，隔多久再认领（秒）
CLAIM_INTERVAL = 0.2
# 集群认领出错后隔多久再试（秒）。自动触发每次多等一份，最多 CLAIM_RETRY_MAX（Quartz 的 dbRetryInterval）；手动触发
# 最多试 CLAIM_ATTEMPTS 次
CLAIM_RETRY_SECONDS = 1
CLAIM_RETRY_MAX = 15
CLAIM_ATTEMPTS = 3


class HandlerCancelledError(Exception):
    """停止到期时处理器被取消（Go 参照里处理器的 ctx 取消）；按失败记结果。"""

    def __init__(self) -> None:
        super().__init__("处理器已被取消（停止服务）")


class JobLogClosedError(Exception):
    """调度器已停止、不再写执行日志。"""

    def __init__(self) -> None:
        super().__init__("调度器已停止，不再写执行日志")


def _wall_millis() -> int:
    return time.time_ns() // 1_000_000


class _Slot:
    """一个处理器的执行权（容量 1，先到先得）：同一处理器同一时刻只执行一次。释放时直接交给最早的等待者。"""

    __slots__ = ("_waiters", "busy")

    def __init__(self) -> None:
        self.busy = False
        self._waiters: deque[asyncio.Future[None]] = deque()

    async def acquire(self) -> None:
        if not self.busy:
            self.busy = True
            return
        waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiters.append(waiter)
        try:
            await waiter
        except asyncio.CancelledError:
            if waiter.done() and not waiter.cancelled():
                self.release()  # 已被交接了执行权、随即被取消：归还
            else:
                with contextlib.suppress(ValueError):
                    self._waiters.remove(waiter)
            raise

    def release(self) -> None:
        while self._waiters:
            waiter = self._waiters.popleft()
            if not waiter.done():
                waiter.set_result(None)  # 执行权直接交给下一个等待者，busy 保持
                return
        self.busy = False


@dataclass(slots=True, eq=False)
class _Entry:
    definition: JobDefinition
    cron: CronExpression
    planned: int  # 下一次触发的计划时刻（毫秒时间戳），可能已过；同 Quartz 触发器的 nextFireTime
    task: asyncio.Task[None] | None = field(default=None)


@dataclass(slots=True, eq=False)
class _Pending:
    """一次排队中的手动触发；cancelled 由 remove 置位。"""

    cancelled: bool = False
    task: asyncio.Task[None] | None = None


class Scheduler:
    """见模块说明。`zone` 是 Cron 换算的时区，也是执行日志里时间的时区（与数据库连接的时区一致）。"""

    def __init__(
        self,
        handlers: Iterable[JobHandler],
        logs: JobLogWriter,
        zone: ZoneInfo,
        *,
        now_millis: Callable[[], int] = _wall_millis,
        log_write_timeout: float = LOG_WRITE_TIMEOUT,
        stop_grace: float = STOP_GRACE,
    ) -> None:
        self._handlers: dict[str, JobHandler] = {handler.name: handler for handler in handlers}
        self._logs = logs
        self._zone = zone
        self._now = now_millis
        self._log_timeout = log_write_timeout
        self._stop_grace = stop_grace
        self._entries: dict[int, _Entry] = {}
        self._paused: dict[int, _Entry] = {}  # 暂停的任务，恢复时从留下的计划时刻接着算
        self._slots: defaultdict[str, _Slot] = defaultdict(_Slot)
        self._pending: dict[int, set[_Pending]] = {}
        self._rejected: dict[int, JobDefinition] = {}  # 表达式无效或不再触发、未能登记的定义
        self._stopping = False
        self._grace_started = False  # stop 到期、开始取消处理器之后为 True
        self._stopped = asyncio.Event()  # standby 时置位：重试等待随即结束
        self._running: set[asyncio.Task[None]] = set()  # 执行中的处理器（含排队的手动触发）
        self._timers: set[asyncio.Task[None]] = set()
        self._handler_tasks: set[asyncio.Future[str | None]] = set()
        self._log_tasks: set[asyncio.Future[Any]] = set()
        self._logs_closed = False
        self.cluster: JobCluster | None = None
        self._poll: asyncio.Task[None] | None = None

    def start_refresh(self) -> None:
        if self.cluster and not self._stopping and self._poll is None:
            self._poll = asyncio.create_task(self.cluster.poll())
            self._timers.add(self._poll)
            self._poll.add_done_callback(self._timers.discard)

    def matches(self, definition: JobDefinition) -> bool:
        entry = self._entries.get(definition.id)
        return entry is not None and entry.definition == definition

    def rejected(self, definition: JobDefinition) -> bool:
        """同一定义已因表达式无效或不再触发被拒绝，集群刷新不必每秒重试和记日志。"""
        return self._rejected.get(definition.id) == definition

    # ---- 登记与查询 ----

    def register(self, *handlers: JobHandler) -> None:
        """追加登记处理器（重名时后者覆盖）。只在装配阶段、开始调度与对外服务之前调用。"""
        for handler in handlers:
            self._handlers[handler.name] = handler

    def has_handler(self, name: str) -> bool:
        """处理器是否已登记（Java 按 Bean 名查找 JobHandler）。"""
        return name in self._handlers

    @property
    def zone(self) -> ZoneInfo:
        return self._zone

    @property
    def stopping(self) -> bool:
        return self._stopping

    def scheduled_ids(self) -> list[int]:
        """调度中的任务编号，升序。"""
        return sorted(self._entries)

    def known_ids(self) -> list[int]:
        """调度中或有排队中手动触发的任务编号，升序（「同步」据此找出库里已没有的任务）。"""
        return sorted(set(self._entries) | set(self._pending))

    # ---- 调度 ----

    def schedule(self, definition: JobDefinition) -> bool:
        """按 definition 替换该任务的调度，返回是否在调度中：表达式不能解析、没有下一次触发或计算出错时只停止旧的调度、
        不登记（不计为调度成功）。正在执行的处理器与排队中的手动触发不受影响。"""
        cron, first, error = self._plan(definition.cron_expression)
        return self._schedule(definition, cron, first, error)

    def schedule_first(self, definition: JobDefinition, first: int) -> bool:
        """同 `schedule`，但第一次触发用调用方先算好的 first（毫秒时间戳；任务创建、修改在写库之前按同一表达式算出，
        对应 Quartz 加入调度时存进触发器的下一次触发时间）：first 已过时立即触发，没有之后的触发时计时随之结束。不会因为
        写库期间这一时刻已过而跳过一次性任务的最后一次触发。"""
        try:
            cron: CronExpression | None = CronExpression.parse(definition.cron_expression)
        except CronParseError:
            cron = None
        return self._schedule(definition, cron, first, None)

    def resume(self, definition: JobDefinition) -> bool:
        """恢复暂停的任务：从暂停时留下的计划时刻接着算，期间错过的按模块说明补。没有留下的（不是暂停而来、表达式已变）
        同 `schedule`。"""
        paused = self._paused.get(definition.id)
        if paused is None or paused.definition.cron_expression != definition.cron_expression:
            return self.schedule(definition)
        return self._schedule(definition, paused.cron, paused.planned, None)

    def _plan(self, expression: str) -> tuple[CronExpression | None, int | None, Exception | None]:
        try:
            cron = CronExpression.parse(expression)
        except CronParseError:
            return None, None, None
        try:
            return cron, cron.first_fire(self._now(), self._zone), None
        except CronEvaluationError as error:
            return cron, None, error

    def _schedule(
        self, definition: JobDefinition, cron: CronExpression | None, first: int | None, error: Exception | None
    ) -> bool:
        self._unschedule(definition.id)
        if self._stopping:
            return False
        extra = {"jobId": definition.id}
        if cron is None or error is not None or first is None:
            self._rejected[definition.id] = definition
        if cron is None:
            logger.warning("定时任务的 CRON 表达式不正确，不调度", extra=extra)
            return False
        if error is not None:
            logger.error("定时任务计算第一次触发时间失败，不调度", extra={**extra, "errorType": type(error).__name__})
            return False
        if first is None:
            logger.info("定时任务没有下一次触发时间，不调度", extra=extra)
            return False
        entry = _Entry(definition, cron, first)
        entry.task = self._spawn_timer(entry)
        self._entries[definition.id] = entry
        return True

    def unschedule(self, job_id: int) -> None:
        """停止该任务的调度（暂停），留下未触发的计划时刻；正在执行的处理器与排队中的手动触发不受影响。"""
        entry = self._entries.get(job_id) or self._paused.get(job_id)
        self._unschedule(job_id)
        if entry is not None:
            self._paused[job_id] = entry

    def remove(self, job_id: int) -> None:
        """任务已删除：停止调度，并取消它排队中、尚未开始的手动触发（Java deleteJob 连同任务的触发器一起删除）。正在
        执行的处理器不受影响。"""
        self._unschedule(job_id)
        for pending in self._pending.pop(job_id, ()):
            pending.cancelled = True

    def _unschedule(self, job_id: int) -> None:
        self._rejected.pop(job_id, None)
        self._paused.pop(job_id, None)
        entry = self._entries.pop(job_id, None)
        if entry is not None and entry.task is not None:
            entry.task.cancel()

    def _spawn_timer(self, entry: _Entry) -> asyncio.Task[None]:
        task = asyncio.ensure_future(self._loop(entry))
        self._timers.add(task)
        task.add_done_callback(self._timers.discard)
        return task

    async def _loop(self, entry: _Entry) -> None:
        extra = {"jobId": entry.definition.id}
        while True:
            remaining = entry.planned - self._now()
            if remaining > 0:
                await asyncio.sleep(remaining / 1000)
                continue
            base = await self._fire(entry)
            try:
                following = entry.cron.next_after(base, self._zone)
            except CronEvaluationError as error:
                logger.error(
                    "定时任务计算下一次触发时间失败，停止调度", extra={**extra, "errorType": type(error).__name__}
                )
                self._retire(entry)
                return
            if following is None:
                logger.info("定时任务没有下一次触发时间，停止调度", extra=extra)
                self._retire(entry)
                return
            entry.planned = following

    def _retire(self, entry: _Entry) -> None:
        """计时结束（没有下一次触发或计算出错）：entry 仍是该任务当前的 entry 时移出调度；已被替换的新 entry 不动。"""
        if self._entries.get(entry.definition.id) is entry:
            del self._entries[entry.definition.id]

    # ---- 触发 ----

    async def _fire(self, entry: _Entry) -> int:
        """Cron 到点：等处理器空闲后在独立的任务里执行，返回计算下一次触发的起点。等待期间任务被替换、暂停、删除或调度器
        停止时，计时协程随之取消，不再执行。"""
        definition = entry.definition
        if self.cluster:
            claimed: asyncio.Future[int] = asyncio.get_running_loop().create_future()
            self._spawn(self._run_cluster(self.cluster, definition, entry.planned, claimed))
            return await claimed
        slot = self._slots[definition.handler_name]
        await slot.acquire()
        self._spawn(self._run_fired(definition, slot))
        now = self._now()
        return now if now - entry.planned > MISFIRE_SECONDS * 1000 else entry.planned

    async def _run_fired(self, definition: JobDefinition, slot: _Slot) -> None:
        try:
            await self._execute(definition, definition.retry_count, definition.retry_interval)
        finally:
            slot.release()

    def trigger(self, definition: JobDefinition) -> None:
        """「执行一次」：后台执行一次、不重试（SchedulerManager#triggerJob 不带重试参数），与同一处理器的其它执行串行；
        立即返回，不等待结果。停止中时什么也不做；排队期间任务被 `remove` 或调度器停止时不再执行。"""
        if self._stopping:
            return
        slot = self._slots[definition.handler_name]
        pending = _Pending()
        self._pending.setdefault(definition.id, set()).add(pending)
        pending.task = self._spawn(self._run_triggered(definition, slot, pending))

    async def _run_triggered(self, definition: JobDefinition, slot: _Slot, pending: _Pending) -> None:
        try:
            await slot.acquire()
        except asyncio.CancelledError:
            self._dequeue(definition.id, pending)
            if self._stopping:
                return  # standby 取消了排队
            raise
        try:
            if self._dequeue(definition.id, pending):
                if self.cluster:
                    await self._run_cluster(self.cluster, definition, None)
                else:
                    await self._execute(definition, 0, 0)
        finally:
            slot.release()

    def _dequeue(self, job_id: int, pending: _Pending) -> bool:
        """排队结束（已取得处理器或调度器停止）：移出排队记录，返回是否仍可开始（未被 remove 取消、未在停止）。"""
        queued = self._pending.get(job_id)
        if queued is not None:
            queued.discard(pending)
            if not queued:
                del self._pending[job_id]
        return not pending.cancelled and not self._stopping

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.ensure_future(coro)
        self._running.add(task)
        task.add_done_callback(self._finished)
        return task

    def _finished(self, task: asyncio.Task[None]) -> None:
        self._running.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.error("定时任务的执行协程异常结束", exc_info=error)

    # ---- 执行 ----

    async def _run_cluster(
        self,
        cluster: JobCluster,
        definition: JobDefinition,
        planned: int | None,
        claimed: asyncio.Future[int] | None = None,
    ) -> None:
        """认领并执行。claimed 由计时协程等待，认领有结果后填入计算下一次触发的起点；它被取消（任务已替换、暂停或删除）
        后不再认领。"""
        manual = planned is None
        lease = Lease(cluster, definition)
        base = planned or 0
        try:
            if planned is None:
                won = await self._claim_manual(lease, definition)
            else:
                won, base = await self._claim(lease, planned, claimed)
        finally:
            if claimed is not None and not claimed.done():
                claimed.set_result(base)
        if not won:
            if lease.uncertain:
                await lease.release()  # 否则同一处理器在一个租期内都不能执行
            return

        renewal = asyncio.create_task(lease.keep_alive())
        try:
            current = await cluster.current(definition, planned)
            if current != definition:
                cluster.wake.set()  # 其他实例改过定义，随即同步本机的调度
            if current is not None:
                await self._execute(current, 0 if manual else current.retry_count, current.retry_interval, lease)
        finally:
            renewal.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await renewal
            if not lease.lost:
                await lease.release()

    async def _claim(self, lease: Lease, planned: int, claimed: asyncio.Future[int] | None) -> tuple[bool, int]:
        """认领一次计划，返回是否取得与计算下一次触发的起点。同一处理器仍在执行时等它结束；本机时钟比 Redis 快时，等到
        Redis 到点再认领，超过 `EARLY_SECONDS` 放弃。Redis 出错时同 Quartz 连不上库：留着本次计划，隔一会用同一令牌
        再认领，恢复后按错过的触发补上；任务暂停、删除或停机时结束。"""
        deadline = time.monotonic() + EARLY_SECONDS
        failures = 0
        while not self._stopping and not (claimed and claimed.cancelled()):
            try:
                status, offset = await lease.claim(planned)
            except Exception as error:
                failures += 1
                logger.warning(
                    "集群任务认领出错，稍后重试",
                    extra={"key": lease.lock, "planned": planned, "errorType": type(error).__name__},
                )
                await self._wait_claim(min(CLAIM_RETRY_SECONDS * failures, CLAIM_RETRY_MAX), claimed)
                deadline = time.monotonic() + EARLY_SECONDS
                continue
            failures = 0
            if status in ("ok", "duplicate"):
                return status == "ok", planned + offset
            if status == "early" and time.monotonic() + offset / 1000 > deadline:
                logger.warning(
                    "本机与 Redis 的时钟相差过大，放弃本次触发", extra={"key": lease.lock, "planned": planned}
                )
                break
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopped.wait(), offset / 1000 if status == "early" else CLAIM_INTERVAL)
        return False, planned

    async def _wait_claim(self, seconds: float, claimed: asyncio.Future[int] | None) -> None:
        """等到下次认领，停机或计时协程被取消（任务已替换、暂停或删除）时提前结束。"""
        stopped = asyncio.ensure_future(self._stopped.wait())
        waits: list[asyncio.Future[Any]] = [stopped] if claimed is None else [stopped, claimed]
        try:
            await asyncio.wait(waits, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stopped.cancel()

    async def _claim_manual(self, lease: Lease, definition: JobDefinition) -> bool:
        """手动触发排队到取得执行锁。接口已经返回成功，Redis 连续出错时写一条失败日志，不静默丢弃。"""
        failures = 0
        while not self._stopping and failures < CLAIM_ATTEMPTS:
            try:
                status, _ = await lease.claim(None)
            except Exception as error:
                failures += 1
                logger.warning(
                    "集群任务认领手动触发出错", extra={"jobId": definition.id, "errorType": type(error).__name__}
                )
                if failures < CLAIM_ATTEMPTS:
                    await asyncio.sleep(CLAIM_RETRY_SECONDS)
                continue
            if status == "ok":
                return True
            failures = 0
            await asyncio.sleep(0.2)
        if failures == CLAIM_ATTEMPTS:
            await self._attempt(definition, 1, None, RuntimeError("Redis 不可用，未取得集群执行锁"))
        return False

    async def _execute(
        self, definition: JobDefinition, retry_count: int, retry_interval: int, lease: Lease | None = None
    ) -> None:
        """JobHandlerInvoker#executeInternal 与 handleException：每次尝试先写 RUNNING 日志再执行处理器，写日志失败时不
        执行处理器、按失败处理（Java 的 createJobLog 在同一个 try 里）。停止开始后不再开始新的尝试（含第一次：到点或
        出队之后、写日志之前停止的同样不执行）。"""
        refire_count = 0
        while True:
            if lease and refire_count and not await lease.renew():
                return
            if self._stopping or (lease and lease.lost):
                return
            success = await self._attempt(definition, refire_count + 1, lease)
            if success or refire_count >= retry_count or (lease and lease.lost):
                return
            if retry_interval > 0:
                try:
                    wait = asyncio.create_task(self._stopped.wait())
                    if lease:
                        lease.retry_wait = wait
                    await asyncio.wait_for(wait, retry_interval / 1000)
                except TimeoutError:
                    pass
                else:
                    return  # 重试等待期间停止
            refire_count += 1

    async def _attempt(
        self, definition: JobDefinition, execute_index: int, lease: Lease | None, refused: Exception | None = None
    ) -> bool:
        """写日志并执行一次。refused 不为 None 时不执行处理器，按这个原因记失败。"""
        begin = datetime.now(self._zone)
        log_id = 0
        result: str | None = None
        failure: BaseException | None = None
        try:
            log_id = await self._write_log(
                self._logs.create_job_log(
                    definition.id, begin, definition.handler_name, definition.handler_param, execute_index
                )
            )
        except Exception as error:
            logger.error("创建定时任务日志失败", extra={"jobId": definition.id, "errorType": type(error).__name__})
            failure = error
        if failure is None:
            try:
                if refused is not None:
                    raise refused
                result = await self._invoke(definition, lease)
            except Exception as error:
                failure = error
        end = datetime.now(self._zone)
        success = failure is None
        if failure is not None:
            result = root_cause_message(failure)
            logger.warning(
                "定时任务执行失败",
                extra={
                    "jobId": definition.id,
                    "handler": definition.handler_name,
                    "executeIndex": execute_index,
                    "rootCause": result,
                },
            )
        if log_id:
            duration = max(0, (end - begin) // timedelta(milliseconds=1))
            try:
                await self._write_log(self._logs.update_job_log_result(log_id, end, duration, success, result))
            except Exception as error:
                logger.error(
                    "记录定时任务执行日志失败",
                    extra={
                        "jobId": definition.id,
                        "logId": log_id,
                        "success": success,
                        "errorType": type(error).__name__,
                    },
                )
        return success

    async def _invoke(self, definition: JobDefinition, lease: Lease | None) -> str | None:
        """执行处理器；未登记时同 Java applicationContext.getBean 的异常。处理器在自己的任务里运行：停止到期时只取消
        处理器，不影响这次尝试之后的结果写入。"""
        handler = self._handlers.get(definition.handler_name)
        if handler is None:
            raise NoSuchBeanDefinitionException(definition.handler_name)
        if self._stopping and self._grace_started:
            raise HandlerCancelledError  # 写日志期间停止已到期：不再开始处理器，按失败记结果
        if lease and lease.lost:
            raise RuntimeError("集群任务失去租约")
        task: asyncio.Future[str | None] = asyncio.ensure_future(handler.execute(definition.handler_param))
        if lease:
            lease.handler = task
        self._handler_tasks.add(task)
        task.add_done_callback(self._handler_tasks.discard)
        try:
            return await task
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise  # 这次尝试本身被取消（停止后的兜底取消），不是处理器被取消
            if lease and lease.lost:
                raise RuntimeError("集群任务失去租约") from None
            raise HandlerCancelledError from None

    async def _write_log(self, coro: Coroutine[Any, Any, Any]) -> Any:
        """写执行日志：限时，不随处理器的取消结束；调度器停止并关闭日志后不再写。"""
        if self._logs_closed:
            coro.close()
            raise JobLogClosedError
        task: asyncio.Future[Any] = asyncio.ensure_future(coro)
        self._log_tasks.add(task)
        task.add_done_callback(self._log_tasks.discard)
        return await asyncio.wait_for(task, self._log_timeout)

    # ---- 停止 ----

    def standby(self) -> None:
        """停止接受触发（`stop` 的第一步，不等待）：此后不再触发、不再开始新的尝试，重试等待与排队的手动触发立即结束，
        调度全部移除、`schedule` 不再登记；正在执行的处理器继续，由随后的 `stop` 等待。应用停机时先于 HTTP 排空调用，
        对应 Spring 先停 SchedulerFactoryBean（SmartLifecycle，Quartz standby）、再优雅关闭 Web 服务器的顺序。可重复
        调用。"""
        if not self._stopping:
            self._stopping = True
            self._stopped.set()
        if self._poll:
            self._poll.cancel()
        for job_id in list(self._entries):
            self._unschedule(job_id)
        queued = [pending for group in self._pending.values() for pending in group]
        self._pending.clear()
        for pending in queued:
            if pending.task is not None:
                pending.task.cancel()

    async def stop(self, wait: float = STOP_WAIT) -> bool:
        """停止调度：不再触发、不再开始新的尝试（重试等待与排队的手动触发立即结束），等计时与正在执行的处理器结束并
        返回 True。`wait` 秒后仍未结束时取消处理器（协作取消），再至多等 `stop_grace` 秒让响应取消的处理器写完执行日志，
        返回 False。等待计时、等待处理器与写执行日志共用这一个总期限（至多 wait + stop_grace）：返回前取消执行日志的
        写入，之后仍在运行的处理器不再写库（调用方随后关库）。"""
        self.standby()
        try:
            unfinished = self._running | self._timers
            if not unfinished:
                return True
            _, unfinished = await asyncio.wait(unfinished, timeout=wait)
            if not unfinished:
                return True
            self._grace_started = True
            for handler_task in list(self._handler_tasks):
                handler_task.cancel()
            _, unfinished = await asyncio.wait(unfinished, timeout=self._stop_grace)
            if unfinished:
                logger.warning("停止调度：取消后仍有处理器未结束，不再等待", extra={"count": len(unfinished)})
                for task in unfinished:
                    task.cancel()
            return False
        finally:
            self._logs_closed = True
            for log_task in list(self._log_tasks):
                log_task.cancel()
