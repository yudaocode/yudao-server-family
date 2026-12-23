"""管理后台 - 定时任务，对应 Java JobController（9be291b8）。JobDO 是 @TenantIgnore 实体，控制器没有 @TenantIgnore：
接口照常要求租户与登录。

参数先绑定与校验、再判定权限（同其它接口）。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.pojo import PageResult
from app.framework.dict import DictApi, Dicts
from app.framework.excel import Sheet, date_time, dict_cell, export_page, integer, long, text, write
from app.framework.security import require_permission
from app.framework.web.params import QueryBinder, default_int, required_int, required_long, required_long_list
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, operator
from app.infra.enums import DICT_TYPE_JOB_STATUS
from app.infra.job.schemas import JobRespVO, JobSaveReqVO
from app.infra.job.service import JobService


def register(routes: RouteGroup, service: JobService, dicts: DictApi) -> None:
    @routes.route(
        "POST",
        "/infra/job/create",
        require_permission("infra:job:create"),
        summary="创建定时任务",
        body=JobSaveReqVO,
        result=int,
    )
    async def create_job(request: Request) -> Response:
        req = await bind_json(request, JobSaveReqVO)
        await authorize(request)
        return success(await service.create_job(operator(request), req))

    @routes.route(
        "PUT",
        "/infra/job/update",
        require_permission("infra:job:update"),
        summary="更新定时任务",
        body=JobSaveReqVO,
        result=bool,
    )
    async def update_job(request: Request) -> Response:
        req = await bind_json(request, JobSaveReqVO)
        await authorize(request)
        await service.update_job(operator(request), req)
        return success(True)

    @routes.route(
        "PUT",
        "/infra/job/update-status",
        require_permission("infra:job:update"),
        summary="更新定时任务的状态",
        query={"id": int, "status": int},
        result=bool,
    )
    async def update_job_status(request: Request) -> Response:
        params = await Params.of(request)
        job_id = required_long(params, "id")
        status = required_int(params, "status")
        await authorize(request)
        await service.update_job_status(operator(request), job_id, status)
        return success(True)

    @routes.route(
        "DELETE",
        "/infra/job/delete",
        require_permission("infra:job:delete"),
        summary="删除定时任务",
        query={"id": int},
        result=bool,
    )
    async def delete_job(request: Request) -> Response:
        job_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_job(operator(request), job_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/infra/job/delete-list",
        require_permission("infra:job:delete"),
        summary="批量删除定时任务",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_job_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await service.delete_job_list(operator(request), ids.values, ids.empty)
        return success(True)

    @routes.route(
        "PUT",
        "/infra/job/trigger",
        require_permission("infra:job:trigger"),
        summary="触发定时任务",
        query={"id": int},
        result=bool,
    )
    async def trigger_job(request: Request) -> Response:
        job_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.trigger_job(job_id)
        return success(True)

    @routes.route(
        "POST", "/infra/job/sync", require_permission("infra:job:create"), summary="同步定时任务", result=bool
    )
    async def sync_job(request: Request) -> Response:
        await authorize(request)
        await service.sync_job()
        return success(True)

    @routes.route(
        "GET",
        "/infra/job/get",
        require_permission("infra:job:query"),
        summary="获得定时任务",
        query={"id": int},
        result=JobRespVO,
    )
    async def get_job(request: Request) -> Response:
        job_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_job(job_id)
        return success(JobRespVO.of(row) if row is not None else None)

    async def job_page(request: Request, export: bool) -> PageResult[JobRespVO]:
        """@Valid JobPageReqVO，再判定权限；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        name, status, handler_name = binder.string("name"), binder.int32("status"), binder.string("handlerName")
        binder.check()
        await authorize(request)
        result = await service.get_job_page(export_page(page) if export else page, name, status, handler_name)
        return result.map(JobRespVO.of)

    @routes.route(
        "GET",
        "/infra/job/page",
        require_permission("infra:job:query"),
        summary="获得定时任务分页",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "name": str | None,
            "status": int | None,
            "handlerName": str | None,
        },
        result=PageResult[JobRespVO],
    )
    async def get_job_page(request: Request) -> Response:
        return success((await job_page(request, False)).to_wire())

    @routes.route(
        "GET",
        "/infra/job/export-excel",
        require_permission("infra:job:export"),
        summary="导出定时任务 Excel",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "name": str | None,
            "status": int | None,
            "handlerName": str | None,
        },
    )
    async def export_job_excel(request: Request) -> Response:
        """JobController#exportJobExcel：定时任务.xls，工作表「数据」。"""
        result = await job_page(request, True)
        lookup = Dicts(dicts)
        sheet = Sheet(
            "数据",
            "任务编号",
            "任务名称",
            "任务状态",
            "处理器的名字",
            "处理器的参数",
            "CRON 表达式",
            "监控超时时间",
            "创建时间",
        )
        for row in result.items:
            sheet.add(
                long(row.id),
                text(row.name),
                await dict_cell(lookup, DICT_TYPE_JOB_STATUS, row.status),
                text(row.handler_name),
                text(row.handler_param),
                text(row.cron_expression),
                integer(row.monitor_timeout),
                date_time(row.create_time),
            )
        return await write("定时任务.xls", sheet)

    @routes.route(
        "GET",
        "/infra/job/get_next_times",
        require_permission("infra:job:query"),
        summary="获得定时任务的下 n 次执行时间",
        query={"id": int, "count": int | None},
        result=list[int],
    )
    async def get_job_next_times(request: Request) -> Response:
        params = await Params.of(request)
        job_id = required_long(params, "id")
        count = default_int(params, "count", 5)
        await authorize(request)
        return success(await service.get_job_next_times(job_id, count))
