"""定时任务，对应 Java JobServiceImpl 与 JobMapper（9be291b8）；调度在 framework/job（python/AGENTS.md
第 9 节）。

infra_job 的 JobDO 标注 @TenantIgnore，表没有 tenant_id 列，所有租户共用。

调度以 infra_job 为准。本地模式只有一个调度实例，任务的改动与调度对齐在同一把进程内的锁里串行：创建、修改（处理器名查重
→ 写库 → 替换调度）、改状态、删除、「执行一次」（确认存在 → 排队）、启动与「同步」（读库 → 对齐调度）。因此同一处理器
名的并发创建只有一个成功，修改的查重用同一约束；删除之后不会再有新的排队，已排队未开始的随删除取消。这把锁只管本进程，
创建和修改另按处理器名持有数据库命名锁，多个实例并发创建同名任务也只有一个成功。直接写库不受约束。

锁内的整段（校验、写库、对齐调度）放进不随请求取消的任务（`PostCommitTasks`，停机时有界等待）：等锁期间与写库之前请求
取消时不做改动，写库开始后客户端断开不会留下已提交而未同步到调度的状态（例如已暂停、已删除的任务继续触发）。写库成功后按
写入的值（锁内与库一致）替换调度、不再读库；写库返回数据库服务端自己的错误（主键冲突、锁等待超时等）时语句没有写入，保持当前
调度；其它错误（连接中断，提交与否不确定）另行重读本次请求涉及的任务、按库对齐调度，重读也失败时只记日志，由「同步」对齐。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, RowMapping
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import Database, LockRow, NamedLockBusyError, auto_id
from app.framework.db.query import GeneratedKeyOverflowError
from app.framework.job import CronEvaluationError, CronExpression, CronParseError, JobDefinition, Scheduler
from app.framework.job import is_valid_expression as is_valid_cron
from app.framework.tasks import PostCommitTasks
from app.infra.enums import (
    JOB_CHANGE_STATUS_EQUALS,
    JOB_CHANGE_STATUS_INVALID,
    JOB_CRON_EXPRESSION_VALID,
    JOB_HANDLER_BEAN_NOT_EXISTS,
    JOB_HANDLER_EXISTS,
    JOB_NOT_EXISTS,
    JOB_STATUS_NORMAL,
    JOB_STATUS_STOP,
    JOB_UPDATE_ONLY_NORMAL_STATUS,
)
from app.infra.job import repository
from app.infra.job.schemas import JobSaveReqVO
from app.infra.models.tables import job

logger = logging.getLogger(__name__)

# get_next_times 的 count 上限。Java 按 count 预分配列表并逐个计算，没有上限；这里超过时按系统异常
MAX_NEXT_TIMES = 10_000
# 写库出错、提交与否不确定时，重读任务的时限（秒）
REFRESH_TIMEOUT = 10.0
# 等待其它实例释放同名处理器命名锁的时限（秒）
HANDLER_LOCK_TIMEOUT = 5.0
HANDLER_LOCK_ROW = LockRow("infra_job", ("name", "status", "handler_name", "cron_expression"))


class SelectByIdsEmptyError(RuntimeError):
    """selectByIds 传入空集合时 MyBatis 生成 `IN ()` 报 SQL 语法错误（系统异常）。"""


class JobScheduleError(RuntimeError):
    """加入调度失败（Quartz SchedulerException）：表达式不再触发或计算出错，事务回滚，按系统异常。"""


class JobNextTimesError(RuntimeError):
    """get_next_times 的参数或表达式不合法（Java IllegalArgumentException），按系统异常。"""


class _Abandoned(Exception):
    """请求在开始写库之前已取消，不做改动。"""


# 事务内主动抛出的错误，随之回滚，不必重读对齐
_NOT_WRITTEN = (ServiceException, JobScheduleError, NamedLockBusyError, _Abandoned)


@dataclass(slots=True)
class _Guard:
    cancelled: bool = False

    def check(self) -> None:
        if self.cancelled:
            raise _Abandoned


@dataclass(frozen=True, slots=True)
class _Plan:
    """写库时算出的第一次触发，提交之后按它调度（`Scheduler.schedule_first`）。"""

    expression: str
    first: int


def not_written(error: BaseException) -> bool:
    """写库返回的是数据库服务端自己的错误（主键或唯一键冲突、锁等待超时等）：这条语句在
    服务端失败、没有写入，事务随之回滚。连接中断、超时等其它错误不能确定是否已提交。"""
    if isinstance(error, GeneratedKeyOverflowError):
        return True
    if not isinstance(error, DBAPIError) or error.connection_invalidated:
        return False
    original = error.orig
    state = getattr(original, "sqlstate", None)
    if isinstance(state, str):
        return not state.startswith(("08", "57P"))  # 连接异常、管理员终止：结果不确定
    detail: Any = original.args[0] if original is not None and original.args else None
    code = getattr(detail, "code", None)  # python-oracledb 的错误对象：驱动自己的错误没有 ORA 错误码
    if isinstance(code, int):
        return code > 0 and not detail.isrecoverable  # 可恢复的是连接、实例中断：结果不确定
    return isinstance(detail, int) and 0 < detail < 2000  # MySQL 服务端错误码；2000 以上是客户端（连接丢失等）


class JobService:
    def __init__(self, database: Database, scheduler: Scheduler, post_commit: PostCommitTasks) -> None:
        self._db = database
        self._scheduler = scheduler
        self._post_commit = post_commit
        self._lock = asyncio.Lock()
        self._sync_version: str | None = None  # 本实例已跟上的「同步」标记（集群）

    # ---- 启动与同步 ----

    async def start(self) -> int:
        """启动时加载开启的任务。处理器未登记的开启任务跳过并记警告：Java 启动只恢复 Quartz 存储（qrtz_*）里已有的任务，
        全新的库什么都不跑，而根 SQL 的 infra_job 有四个开启的其它模块任务（如每 5 秒的 ai2IndexJob）。"""
        if self._scheduler.cluster:
            self._sync_version = await self._scheduler.cluster.sync_version()
        count = await self._serialized(lambda _: self._reconcile_all(schedule_unknown=False))
        self._scheduler.start_refresh()
        logger.info("定时任务调度已启动", extra={"count": count})
        return count

    async def sync_job(self) -> None:
        """JobServiceImpl#syncJob：按库重建调度。开启的任务（含处理器未登记的，到点写失败日志）重新调度，暂停的与库里已
        删除的停止调度。Java 各实例共用一份触发器，集群模式下登记这次同步，其它实例随之重建，不再补同步之前错过的
        触发。"""

        async def section(_: _Guard) -> int:
            count = await self._reconcile_all(schedule_unknown=True)
            if self._scheduler.cluster:
                self._sync_version = await self._scheduler.cluster.mark_synced()
            return count

        count = await self._serialized(section)
        logger.info("[syncJob][同步完成]", extra={"count": count})

    async def current(self, definition: JobDefinition, planned: int | None) -> JobDefinition | None:
        """取得租约后按库复核，返回这次执行用的定义，不应执行时返回 None。手动触发（planned 为 None）只要任务还在，就按
        触发时的定义执行（Java 的参数随触发器保存）；到点触发按库里最新的定义执行，任务已暂停、换了处理器（新处理器
        另行认领）或新表达式在 planned 不触发时不执行。"""
        row = await self.get_job(definition.id)
        if row is None:
            return None
        if planned is None:
            return definition
        latest = _definition_of(row)
        if row["status"] != JOB_STATUS_NORMAL or latest.handler_name != definition.handler_name:
            return None
        if latest.cron_expression != definition.cron_expression:
            cron = CronExpression.parse(latest.cron_expression)
            if cron.next_after(planned - 1000, self._scheduler.zone) != planned:
                return None
        return latest

    async def refresh(self) -> None:
        """在管理操作的同一把锁下同步其他实例提交的变更。"""
        async with self._lock:
            if not await self._follow_sync():
                await self._reconcile_all(schedule_unknown=False, refresh=True)

    async def _follow_sync(self) -> bool:
        """别的实例点过「同步」时，本实例也从当前时刻重建调度（含暂停的），返回是否重建过。调用方持有锁。"""
        version = await self._scheduler.cluster.sync_version() if self._scheduler.cluster else None
        if version is None or version == self._sync_version:
            return False
        await self._reconcile_all(schedule_unknown=True)
        self._sync_version = version
        return True

    async def _reconcile_all(self, *, schedule_unknown: bool, refresh: bool = False) -> int:
        """按 infra_job 全量对齐调度：开启的重新调度，暂停的与库里已没有的停止调度。读库失败时不改动当前调度。"""
        async with self._db.session() as session:
            rows = await repository.select_all(session)
        present = {row["id"] for row in rows}
        # 含只有排队中手动触发的任务：库里已删除（含直接写库）时取消这些排队
        for job_id in self._scheduler.known_ids():
            if job_id not in present:
                logger.info("定时任务已不在库中，停止调度", extra={"jobId": job_id})
                self._scheduler.remove(job_id)
        count = 0
        for row in rows:
            if refresh and row["status"] == JOB_STATUS_NORMAL:
                definition = _definition_of(row)
                if self._scheduler.matches(definition):
                    count += 1
                    continue
                if self._scheduler.rejected(definition):
                    continue
                if not self._scheduler.has_handler(row["handler_name"]):
                    self._scheduler.unschedule(row["id"])
                    continue
            if self._apply(row, schedule_unknown=schedule_unknown, restart=not refresh):
                count += 1
        return count

    def _apply(self, row: Mapping[Any, Any] | None, *, schedule_unknown: bool, restart: bool = False) -> bool:
        """按任务的当前状态替换调度：开启的调度，暂停的停止调度（排队中的手动触发保留）。恢复的任务从暂停时留下的计划时刻
        接着算；restart（启动、「同步」）时都从当前时刻重算，暂停的同 Java 先加入调度再暂停；「同步」不看处理器是否
        登记。"""
        if row is None:
            return False
        if row["status"] != JOB_STATUS_NORMAL:
            if restart and (schedule_unknown or self._scheduler.has_handler(row["handler_name"])):
                self._scheduler.schedule(_definition_of(row))
            self._scheduler.unschedule(row["id"])
            return False
        if not self._scheduler.has_handler(row["handler_name"]):
            if not schedule_unknown:
                logger.warning(
                    "定时任务的处理器未登记，启动时跳过；「同步」后按 Java 调度",
                    extra={"jobId": row["id"], "handler": row["handler_name"]},
                )
                self._scheduler.unschedule(row["id"])
                return False
            logger.warning(
                "定时任务的处理器未登记，到点将写失败日志", extra={"jobId": row["id"], "handler": row["handler_name"]}
            )
        definition = _definition_of(row)
        return self._scheduler.schedule(definition) if restart else self._scheduler.resume(definition)

    def _apply_planned(self, row: Mapping[Any, Any], plan: _Plan) -> bool:
        """创建、修改提交之后按事务里算好的第一次触发调度：已过时立即触发一次。行不是开启状态、表达式与计算时不同或处理器
        未登记时同 `_apply`。"""
        if (
            row["status"] != JOB_STATUS_NORMAL
            or row["cron_expression"] != plan.expression
            or not self._scheduler.has_handler(row["handler_name"])
        ):
            return self._apply(row, schedule_unknown=True)
        return self._scheduler.schedule_first(_definition_of(row), plan.first)

    # ---- 串行与不随请求取消 ----

    async def _serialized[T](self, section: Callable[[_Guard], Awaitable[T]]) -> T:
        """在进程内的锁里执行 section，且不随请求取消（见模块说明）。section 在开始写库前调用 `guard.check()`：
        请求在此之前已取消时不再写库。"""
        guard = _Guard()
        result: list[T] = []

        async def body() -> None:
            async with self._lock:
                if guard.cancelled:
                    return
                try:
                    result.append(await section(guard))
                except _Abandoned:
                    return

        try:
            await self._post_commit.run(body())
        except asyncio.CancelledError:
            guard.cancelled = True
            raise
        return result[0]

    async def _realign(self, conditions: Sequence[ColumnElement[bool]], ids: Sequence[int], plan: _Plan | None) -> None:
        """写库出错、提交与否不确定时对齐调度：按库重读 conditions 选中的任务，未删除的按状态替换调度（plan 不为 None 时
        按写库前算好的第一次触发，同写库成功的路径），ids 中已不在库中的停止调度并取消排队中的手动触发。重读失败时保留
        当前调度、记日志。调用方持有锁。"""
        try:
            async with asyncio.timeout(REFRESH_TIMEOUT), self._db.session() as session:
                rows = await repository.select_matching(session, *conditions)
        except Exception as error:
            logger.error(
                "写库出错后重读定时任务失败，调度可能与库不一致，请执行「同步」",
                extra={"jobIds": list(ids), "errorType": type(error).__name__},
            )
            return
        present = {row["id"] for row in rows}
        for row in rows:
            if plan is not None:
                self._apply_planned(row, plan)
            else:
                self._apply(row, schedule_unknown=True)
        for job_id in ids:
            if job_id not in present:
                self._scheduler.remove(job_id)

    # ---- 创建、修改 ----

    @contextlib.asynccontextmanager
    async def _handler_transaction(self, handler_name: str) -> AsyncIterator[AsyncSession]:
        """按处理器名持有数据库命名锁的事务，查重到提交之间与其它实例互斥（Java 靠 Quartz 的 JobKey 挡住同名）。
        别的实例正在改同名任务时短暂等待，超过 HANDLER_LOCK_TIMEOUT 抛 NamedLockBusyError，按系统异常。"""
        deadline = time.monotonic() + HANDLER_LOCK_TIMEOUT
        async with contextlib.AsyncExitStack() as stack:
            while True:
                try:
                    lock = self._db.locked_transaction("job", handler_name, row=HANDLER_LOCK_ROW)
                    session = await stack.enter_async_context(lock)
                    break
                except NamedLockBusyError:
                    if time.monotonic() >= deadline:
                        raise
                await asyncio.sleep(0.05)
            yield session

    async def create_job(self, operator: int | None, req: JobSaveReqVO) -> int:
        """JobServiceImpl#createJob：校验 CRON、处理器名唯一（selectOne：同名多行为系统异常）、处理器已登记；
        插入后加入调度，Java 加入 Quartz 时表达式不再触发（如过去的年份）或计算出错会抛异常、事务回滚，这里在同一事务
        里写库之后按此刻重算第一次触发（写库期间一次性表达式的唯一触发已过时同 Java 回滚、按系统异常），提交后按它调度，
        提交前恰好已过的立即触发一次。请求里的 id 照写（BeanUtils 同名映射）；Java 先以 INIT 插入、加入调度后改为
        NORMAL，结果与直接写 NORMAL 相同。负数编号：MySQL 插入后回填生成键越界，createJob 有事务、随之回滚，不留行；
        PostgreSQL 主键取序列值，请求编号不生效。"""
        assert req.name is not None and req.handler_name is not None and req.cron_expression is not None
        assert req.retry_count is not None and req.retry_interval is not None
        _validate_cron(req.cron_expression)
        handler_name, expression = req.handler_name, req.cron_expression
        values: dict[str, Any] = {
            "name": req.name,
            "status": JOB_STATUS_NORMAL,
            "handler_name": handler_name,
            "cron_expression": expression,
            "retry_count": req.retry_count,
            "retry_interval": req.retry_interval,
            "monitor_timeout": req.monitor_timeout if req.monitor_timeout is not None else 0,
            **auto_id(req.id),
        }
        if req.handler_param is not None:
            values["handler_param"] = req.handler_param

        async def section(guard: _Guard) -> int:
            now = self._db.now()
            plan: _Plan | None = None
            try:
                async with self._handler_transaction(handler_name) as session:
                    if await repository.select_by_handler_name(session, handler_name) is not None:
                        raise ServiceException.of(JOB_HANDLER_EXISTS)
                    self._validate_handler_exists(handler_name)
                    guard.check()
                    now = self._db.now()
                    new_id = await repository.insert_job(session, values, now, operator)
                    plan = self._plan_first(expression)  # 计算不出第一次触发时抛错，事务回滚
            except _NOT_WRITTEN:
                raise
            except Exception as error:
                if not not_written(error):
                    await self._realign(_inserted_conditions(values, now, operator), [], None)
                raise
            assert plan is not None
            self._apply_planned({**values, "id": new_id, "handler_param": values.get("handler_param")}, plan)
            return new_id

        return await self._serialized(section)

    async def update_job(self, operator: int | None, req: JobSaveReqVO) -> None:
        """JobServiceImpl#updateJob：只有开启状态可以修改；handlerParam 为 null 时不改（updateById 跳过 null），
        monitorTimeout 为 null 时写 0。处理器名改成其它未删除任务在用的名字时报 1_001_001_001（Java 不校验，Quartz
        仍按旧名执行；这里按任务编号调度、执行新处理器，与 Go 相同）。"""
        assert req.name is not None and req.handler_name is not None and req.cron_expression is not None
        assert req.retry_count is not None and req.retry_interval is not None
        _validate_cron(req.cron_expression)
        handler_name, expression = req.handler_name, req.cron_expression
        values: dict[str, Any] = {
            "name": req.name,
            "handler_name": handler_name,
            "cron_expression": expression,
            "retry_count": req.retry_count,
            "retry_interval": req.retry_interval,
            "monitor_timeout": req.monitor_timeout if req.monitor_timeout is not None else 0,
        }
        if req.handler_param is not None:
            values["handler_param"] = req.handler_param

        async def section(guard: _Guard) -> None:
            if req.id is None:
                raise ServiceException.of(JOB_NOT_EXISTS)  # selectById(null) 返回 null
            plan: _Plan | None = None
            try:
                async with self._handler_transaction(handler_name) as session:
                    # 持锁后再读：别的实例可能刚改名，锁外读到的旧名字不能用来跳过查重
                    current = await repository.select_by_id(session, req.id)
                    if current is None:
                        raise ServiceException.of(JOB_NOT_EXISTS)
                    if current["status"] != JOB_STATUS_NORMAL:
                        raise ServiceException.of(JOB_UPDATE_ONLY_NORMAL_STATUS)
                    self._validate_handler_exists(handler_name)
                    if (
                        handler_name != current["handler_name"]
                        and await repository.select_other_by_handler_name(session, handler_name, req.id) is not None
                    ):
                        raise ServiceException.of(JOB_HANDLER_EXISTS)
                    guard.check()
                    await repository.update_by_id(session, req.id, values, self._db.now(), operator)
                    plan = self._plan_first(expression)
            except _NOT_WRITTEN:
                raise
            except Exception as error:
                if not not_written(error):
                    await self._realign([job.c.id == req.id], [req.id], None)
                raise
            assert plan is not None
            self._apply_planned({**current, **values}, plan)

        await self._serialized(section)

    async def update_job_status(self, operator: int | None, job_id: int, status: int) -> None:
        """JobServiceImpl#updateJobStatus：只能改为开启或暂停，且与当前状态不同。"""
        if status not in (JOB_STATUS_NORMAL, JOB_STATUS_STOP):
            raise ServiceException.of(JOB_CHANGE_STATUS_INVALID)

        async def section(guard: _Guard) -> None:
            current = await self._validate_exists(job_id)
            if current["status"] == status:
                raise ServiceException.of(JOB_CHANGE_STATUS_EQUALS)
            await self._follow_sync()  # 恢复之前先丢掉同步前留下的计划时刻
            guard.check()
            try:
                async with self._db.session() as session, session.begin():
                    await repository.update_by_id(session, job_id, {"status": status}, self._db.now(), operator)
            except Exception as error:
                if not not_written(error):
                    await self._realign([job.c.id == job_id], [job_id], None)
                raise
            self._apply({**current, "status": status}, schedule_unknown=True)

        await self._serialized(section)

    async def trigger_job(self, job_id: int) -> None:
        """JobServiceImpl#triggerJob：校验存在后在后台执行一次，不等待结果、不重试，暂停的任务同样执行。确认存在与排队在
        锁内，与删除互斥：删除之后不会再排队。"""

        async def section(_: _Guard) -> None:
            current = await self._validate_exists(job_id)
            self._scheduler.trigger(_definition_of(current))

        await self._serialized(section)

    # ---- 删除 ----

    async def delete_job(self, operator: int | None, job_id: int) -> None:
        """JobServiceImpl#deleteJob：逻辑删除（写 updater）后停止调度，并取消排队中、尚未开始的手动执行。"""

        async def section(guard: _Guard) -> None:
            await self._validate_exists(job_id)
            await self._delete_locked(guard, operator, [job_id])

        await self._serialized(section)

    async def delete_job_list(self, operator: int | None, ids: Sequence[int], empty: bool) -> None:
        """JobServiceImpl#deleteJobList：先 selectByIds（空集合报系统异常）；不校验存在，删除后同单个删除。"""
        if empty:
            raise SelectByIdsEmptyError("JobServiceImpl#deleteJobList selectByIds 空集合")

        async def section(guard: _Guard) -> None:
            await self._delete_locked(guard, operator, list(ids))

        await self._serialized(section)

    async def _delete_locked(self, guard: _Guard, operator: int | None, ids: list[int]) -> None:
        guard.check()
        try:
            async with self._db.session() as session, session.begin():
                await repository.delete_by_ids(session, ids, self._db.now(), operator)
        except Exception as error:
            if not not_written(error):
                await self._realign([job.c.id.in_(ids)], ids, None)
            raise
        for job_id in ids:
            self._scheduler.remove(job_id)

    # ---- 查询 ----

    async def get_job(self, job_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_by_id(session, job_id)

    async def get_job_page(
        self, page: PageParam, name: str | None, status: int | None, handler_name: str | None
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_page(session, page, name, status, handler_name)

    async def get_job_next_times(self, job_id: int, count: int) -> list[int]:
        """JobController#getJobNextTimes：任务不存在返回空列表；表达式不能解析时按系统异常（CronUtils 抛
        IllegalArgumentException），count 为负数同样（ArrayList 的容量不合法），超过上限同样。返回毫秒时间戳。"""
        found = await self.get_job(job_id)
        if found is None:
            return []
        expression = found["cron_expression"]
        try:
            CronExpression.parse(expression)
        except CronParseError as error:
            raise JobNextTimesError(f"CRON 表达式 {expression!r} 不正确") from error
        if count < 0:
            raise JobNextTimesError(f"Illegal Capacity: {count}")
        if count > MAX_NEXT_TIMES:
            raise JobNextTimesError(f"count {count} 超过上限 {MAX_NEXT_TIMES}")
        now = self._db.now()
        zone = self._scheduler.zone
        # 计算在线程里进行：count 大或表达式稀疏时不卡事件循环；表达式在线程里重新解析，不与调度共享状态
        return await asyncio.to_thread(_next_times, expression, int(now.timestamp() * 1000), count, zone)

    # ---- 校验与计划 ----

    async def _validate_exists(self, job_id: int | None) -> RowMapping:
        if job_id is None:
            raise ServiceException.of(JOB_NOT_EXISTS)  # selectById(null) 返回 null
        async with self._db.session() as session:
            found = await repository.select_by_id(session, job_id)
        if found is None:
            raise ServiceException.of(JOB_NOT_EXISTS)
        return found

    def _validate_handler_exists(self, handler_name: str) -> None:
        """Java 按 Bean 名查找 JobHandler；这里只在登记的处理器里找，Java 的「Bean 类型不正确」（1_001_001_007）
        不会出现。"""
        if not self._scheduler.has_handler(handler_name):
            raise ServiceException.of(JOB_HANDLER_BEAN_NOT_EXISTS)

    def _plan_first(self, expression: str) -> _Plan:
        """Quartz scheduleJob、rescheduleJob 先计算第一次触发：没有时抛 SchedulerException（「will never fire」），
        计算出错时抛运行时异常，都按系统异常。Java 在事务里插入或更新之后、提交之前计算并存进触发器，提交后到点（已过时
        按 Cron 触发器默认的 misfire 策略立即触发一次）。"""
        try:
            cron = CronExpression.parse(expression)
            first = cron.first_fire(int(self._db.now().timestamp() * 1000), self._scheduler.zone)
        except (CronParseError, CronEvaluationError) as error:
            raise JobScheduleError(f"计算 CRON 表达式的第一次触发时间失败：{type(error).__name__}") from error
        if first is None:
            raise JobScheduleError(f"Based on configured schedule, the given trigger will never fire: {expression!r}")
        return _Plan(expression, first)


def _validate_cron(expression: str) -> None:
    if not is_valid_cron(expression):
        raise ServiceException.of(JOB_CRON_EXPRESSION_VALID)


def _definition_of(row: Mapping[Any, Any]) -> JobDefinition:
    return JobDefinition(
        id=row["id"],
        handler_name=row["handler_name"],
        handler_param=row["handler_param"],
        cron_expression=row["cron_expression"],
        retry_count=row["retry_count"],
        retry_interval=row["retry_interval"],
    )


def _next_times(expression: str, after_millis: int, count: int, zone: ZoneInfo) -> list[int]:
    return CronExpression.parse(expression).next_times(after_millis, count, zone)


def _inserted_conditions(values: Mapping[str, Any], now: datetime, operator: int | None) -> list[ColumnElement[bool]]:
    """创建写库出错、提交与否不确定时，库里能归属本次写入的行：自增编号未知，按写入的各列（含创建者、前后 1 秒的创建
    时间，值为 None、取列默认值的不比较）匹配，显式编号时再比较编号。锁内查重时没有同名处理器的未删除任务，同一进程
    不会另有匹配的行。"""
    conditions: list[ColumnElement[bool]] = [
        job.c.handler_name == values["handler_name"],
        job.c.name == values["name"],
        job.c.status == values["status"],
        job.c.cron_expression == values["cron_expression"],
        job.c.retry_count == values["retry_count"],
        job.c.retry_interval == values["retry_interval"],
        job.c.monitor_timeout == values["monitor_timeout"],
        job.c.create_time.between(now - timedelta(seconds=1), now + timedelta(seconds=1)),
    ]
    if values.get("handler_param") is not None:
        conditions.append(job.c.handler_param == values["handler_param"])
    if operator is not None:
        conditions.append(job.c.creator == str(operator))
    if "id" in values:
        conditions.append(job.c.id == values["id"])
    return conditions
