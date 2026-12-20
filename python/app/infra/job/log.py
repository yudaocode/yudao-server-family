"""定时任务日志：详情与分页，对应 Java JobLogController、JobLogServiceImpl、JobLogMapper（9be291b8）。

JobLogDO 标注 @TenantIgnore（表没有 tenant_id 列），所有租户看到同一批日志；接口本身不忽略租户，请求仍要带租户。
两个接口的权限码都是 `infra:job:query`，参数先绑定再判定权限（同其它接口）。

尚未实现：执行器写日志（JobLogServiceImpl#createJobLog、updateJobLogResultAsync，由 Quartz 的 JobHandlerInvoker
调用）与清理（cleanJobLog）、调度器本身、导出 Excel（`/infra/job-log/export-excel`）。这里只读取已有的日志行。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import RowMapping, select
from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import (
    Database,
    between_if_present,
    eq_if_present,
    first_mapping,
    like_if_present,
    not_deleted,
    paginate,
)
from app.framework.security import require_permission
from app.framework.web.params import FORMAT_FIRST, QueryBinder, required_long
from app.framework.web.request import Params
from app.framework.web.result import RespModel, success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize
from app.infra.models.tables import job_log


class JobLogRespVO(RespModel):
    id: int
    job_id: int
    handler_name: str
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


def register(routes: RouteGroup, service: JobLogService) -> None:
    """管理后台 - 定时任务日志。导出 Excel 不在本阶段。"""

    @routes.route("GET", "/infra/job-log/get", require_permission("infra:job:query"), summary="获得定时任务日志")
    async def get_job_log(request: Request) -> Response:
        log_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_job_log(log_id)
        return success(JobLogRespVO.of(row) if row is not None else None)

    @routes.route("GET", "/infra/job-log/page", require_permission("infra:job:query"), summary="获得定时任务日志分页")
    async def get_job_log_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        job_id = binder.int64("jobId")
        handler_name = binder.string("handlerName")
        begin_time = binder.pattern_date_time("beginTime", FORMAT_FIRST)
        end_time = binder.pattern_date_time("endTime", FORMAT_FIRST)
        status = binder.int32("status")
        binder.check()
        await authorize(request)
        result = await service.get_job_log_page(
            page, job_id=job_id, handler_name=handler_name, begin_time=begin_time, end_time=end_time, status=status
        )
        return success(result.to_wire())
