"""定时任务日志：详情、分页与执行器的写入、清理，对应 Java JobLogController、JobLogServiceImpl、JobLogMapper
（9be291b8）。

JobLogDO 标注 @TenantIgnore（表没有 tenant_id 列），所有租户看到同一批日志；接口本身不忽略租户，请求仍要带租户。
两个接口的权限码都是 `infra:job:query`，参数先绑定再判定权限（同其它接口）。

`JobLogService` 同时是调度器的 `JobLogWriter`（Java JobLogFrameworkService）：`create_job_log` 写一条运行中的日志，
`update_job_log_result` 记结果，`clean_job_log` 是 jobLogCleanJob 的清理。导出 Excel（`/infra/job-log/export-excel`）
不在这里。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import RowMapping, insert, select, update
from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import (
    Database,
    between_if_present,
    eq_if_present,
    first_mapping,
    insert_returning_id,
    like_if_present,
    not_deleted,
    paginate,
)
from app.framework.db.clean import clean_before
from app.framework.dict import DictApi, Dicts
from app.framework.excel import Sheet, date_time, dict_cell, export_page, integer, long, text, write
from app.framework.security import require_permission
from app.framework.web.params import FORMAT_FIRST, QueryBinder, required_long
from app.framework.web.request import Params
from app.framework.web.result import RespModel, success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize
from app.infra.enums import (
    DICT_TYPE_JOB_LOG_STATUS,
    JOB_LOG_STATUS_FAILURE,
    JOB_LOG_STATUS_RUNNING,
    JOB_LOG_STATUS_SUCCESS,
)
from app.infra.models.tables import job_log


class JobLogRespVO(RespModel):
    id: int
    job_id: int
    handler_name: str | None
    handler_param: str | None
    execute_index: int
    begin_time: datetime | None
    end_time: datetime | None
    duration: int | None
    status: int
    result: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> JobLogRespVO:
        return cls(
            id=row["id"],
            job_id=row["job_id"],
            handler_name=row["handler_name"],
            handler_param=row["handler_param"],
            execute_index=row["execute_index"],
            begin_time=row["begin_time"],
            end_time=row["end_time"],
            duration=row["duration"],
            status=row["status"],
            result=row["result"],
            create_time=row["create_time"],
        )


class JobLogService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def create_job_log(
        self, job_id: int, begin_time: datetime, handler_name: str, handler_param: str | None, execute_index: int
    ) -> int:
        """JobLogServiceImpl#createJobLog：写一条运行中的日志（没有事务）。调度线程没有登录用户：creator、updater 不写，
        取列默认值（MyBatis-Plus 只插入非 null 的字段）；result 同样不写（列默认空串）。create_time、update_time 由
        DefaultDBFieldHandler 填充。"""
        now = self._db.now()
        values: dict[str, object] = {
            "job_id": job_id,
            "handler_name": handler_name,
            "execute_index": execute_index,
            "begin_time": begin_time,
            "status": JOB_LOG_STATUS_RUNNING,
            "create_time": now,
            "update_time": now,
        }
        if handler_param is not None:
            values["handler_param"] = handler_param
        async with self._db.session() as session, session.begin():
            return await insert_returning_id(session, insert(job_log).values(values))

    async def update_job_log_result(
        self, log_id: int, end_time: datetime, duration: int, success: bool, result: str | None
    ) -> None:
        """JobLogServiceImpl#updateJobLogResultAsync：按编号写结束时间、时长、状态与结果；result 为 None 时不写
        （updateById 跳过 null）。结果超出列宽时按数据库的严格模式写库失败，日志停在运行中（Java 同样只记错误）。"""
        values: dict[str, object] = {
            "end_time": end_time,
            "duration": duration,
            "status": JOB_LOG_STATUS_SUCCESS if success else JOB_LOG_STATUS_FAILURE,
            "update_time": self._db.now(),
        }
        if result is not None:
            values["result"] = result
        async with self._db.session() as session, session.begin():
            await session.execute(update(job_log).where(not_deleted(job_log), job_log.c.id == log_id).values(values))

    async def clean_job_log(self, exceed_day: int, delete_limit: int) -> int:
        """JobLogServiceImpl#cleanJobLog：物理删除创建时间早于 exceed_day 天前的日志，每批 delete_limit 行。"""
        return await clean_before(self._db, "infra_job_log", "create_time", exceed_day, delete_limit)

    async def get_job_log(self, log_id: int) -> RowMapping | None:
        """JobLogServiceImpl#getJobLog（selectById：逻辑删除过滤，不按租户）。"""
        stmt = select(job_log).where(not_deleted(job_log), job_log.c.id == log_id)
        async with self._db.session() as session:
            return await first_mapping(session, stmt.limit(1))

    async def get_job_log_page(
        self,
        page: PageParam,
        *,
        job_id: int | None,
        handler_name: str | None,
        begin_time: datetime | None,
        end_time: datetime | None,
        status: int | None,
    ) -> PageResult[JobLogRespVO]:
        """JobLogMapper#selectPage：eqIfPresent jobId，likeIfPresent handlerName，geIfPresent beginTime（begin_time
        不早于），leIfPresent endTime（end_time 不晚于；end_time 为 NULL 的行不命中），eqIfPresent status，id 倒序。"""
        stmt = select(job_log).where(
            not_deleted(job_log),
            eq_if_present(job_log.c.job_id, job_id),
            like_if_present(job_log.c.handler_name, handler_name),
            between_if_present(job_log.c.begin_time, begin_time, None),
            between_if_present(job_log.c.end_time, None, end_time),
            eq_if_present(job_log.c.status, status),
        )
        async with self._db.session() as session:
            result = await paginate(session, stmt, [job_log.c.id.desc()], page)
        return result.map(JobLogRespVO.of)


def register(routes: RouteGroup, service: JobLogService, dicts: DictApi) -> None:
    """管理后台 - 定时任务日志。"""

    async def job_log_page(request: Request, export: bool) -> PageResult[JobLogRespVO]:
        """@Valid JobLogPageReqVO，再判定权限；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        job_id = binder.int64("jobId")
        handler_name = binder.string("handlerName")
        begin_time = binder.pattern_date_time("beginTime", FORMAT_FIRST)
        end_time = binder.pattern_date_time("endTime", FORMAT_FIRST)
        status = binder.int32("status")
        binder.check()
        await authorize(request)
        return await service.get_job_log_page(
            export_page(page) if export else page,
            job_id=job_id,
            handler_name=handler_name,
            begin_time=begin_time,
            end_time=end_time,
            status=status,
        )

    @routes.route(
        "GET",
        "/infra/job-log/export-excel",
        require_permission("infra:job:export"),
        summary="导出定时任务日志 Excel",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "jobId": int | None,
            "handlerName": str | None,
            "beginTime": str | None,
            "endTime": str | None,
            "status": int | None,
        },
    )
    async def export_job_log_excel(request: Request) -> Response:
        """JobLogController#exportJobLogExcel：任务日志.xls，工作表「数据」。"""
        result = await job_log_page(request, True)
        lookup = Dicts(dicts)
        sheet = Sheet(
            "数据",
            "日志编号",
            "任务编号",
            "处理器的名字",
            "处理器的参数",
            "第几次执行",
            "开始执行时间",
            "结束执行时间",
            "执行时长",
            "任务状态",
            "结果数据",
            "创建时间",
        )
        for row in result.items:
            sheet.add(
                long(row.id),
                long(row.job_id),
                text(row.handler_name),
                text(row.handler_param),
                integer(row.execute_index),
                date_time(row.begin_time),
                date_time(row.end_time),
                integer(row.duration),
                await dict_cell(lookup, DICT_TYPE_JOB_LOG_STATUS, row.status),
                text(row.result),
                date_time(row.create_time),
            )
        return await write("任务日志.xls", sheet)

    @routes.route(
        "GET",
        "/infra/job-log/get",
        require_permission("infra:job:query"),
        summary="获得定时任务日志",
        query={"id": int},
        result=JobLogRespVO,
    )
    async def get_job_log(request: Request) -> Response:
        log_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_job_log(log_id)
        return success(JobLogRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/infra/job-log/page",
        require_permission("infra:job:query"),
        summary="获得定时任务日志分页",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "jobId": int | None,
            "handlerName": str | None,
            "beginTime": str | None,
            "endTime": str | None,
            "status": int | None,
        },
        result=PageResult[JobLogRespVO],
    )
    async def get_job_log_page(request: Request) -> Response:
        return success((await job_log_page(request, False)).to_wire())
