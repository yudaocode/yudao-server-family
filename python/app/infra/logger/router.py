"""管理后台 - API 访问日志、API 错误日志，对应 Java ApiAccessLogController、ApiErrorLogController。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.pojo import PageResult
from app.framework.dict import DictApi, Dicts
from app.framework.excel import Sheet, date_time, dict_cell, export_page, integer, long, text, write
from app.framework.security import require_permission
from app.framework.web.params import FORMAT_FIRST, QueryBinder, required_int, required_long
from app.framework.web.request import Params
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import operator, tenant_scope
from app.infra.enums import DICT_TYPE_API_ERROR_LOG_PROCESS_STATUS, DICT_TYPE_OPERATE_TYPE, DICT_TYPE_USER_TYPE
from app.infra.logger.schemas import ApiAccessLogRespVO, ApiErrorLogRespVO
from app.infra.logger.service import ApiLogService

_ACCESS_LOG_HEADERS = (
    "日志主键",
    "链路追踪编号",
    "用户编号",
    "用户类型",
    "应用名",
    "请求方法名",
    "请求地址",
    "请求参数",
    "响应结果",
    "用户 IP",
    "浏览器 UA",
    "操作模块",
    "操作名",
    "操作分类",
    "开始请求时间",
    "结束请求时间",
    "执行时长",
    "结果码",
    "结果提示",
)

_ERROR_LOG_HEADERS = (
    "编号",
    "链路追踪编号",
    "用户编号",
    "用户类型",
    "应用名",
    "请求方法名",
    "请求地址",
    "请求参数",
    "用户 IP",
    "浏览器 UA",
    "异常发生时间",
    "异常名",
    "异常导致的消息",
    "异常导致的根消息",
    "异常的栈轨迹",
    "异常发生的类全名",
    "异常发生的类文件",
    "异常发生的方法名",
    "异常发生的方法所在行",
    "处理状态",
    "处理时间",
    "处理用户编号",
    "创建时间",
)


def register(routes: RouteGroup, service: ApiLogService, dicts: DictApi) -> None:
    _register_access_log(routes, service, dicts)
    _register_error_log(routes, service, dicts)


def _register_access_log(routes: RouteGroup, service: ApiLogService, dicts: DictApi) -> None:
    @routes.route(
        "GET",
        "/infra/api-access-log/get",
        require_permission("infra:api-access-log:query"),
        summary="获得 API 访问日志",
        query={"id": int},
        result=ApiAccessLogRespVO,
    )
    async def get_api_access_log(request: Request) -> Response:
        log_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_api_access_log(scope, log_id)
        return success(ApiAccessLogRespVO.of(row) if row is not None else None)

    async def access_log_page(request: Request, export: bool) -> PageResult[ApiAccessLogRespVO]:
        """@Valid ApiAccessLogPageReqVO，再取租户（判定权限）；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        user_id, user_type = binder.int64("userId"), binder.int32("userType")
        application_name, request_url = binder.string("applicationName"), binder.string("requestUrl")
        begin_time = binder.time_range("beginTime")
        duration, result_code = binder.int32("duration"), binder.int32("resultCode")
        binder.check()
        scope = await tenant_scope(request)
        result = await service.get_api_access_log_page(
            scope,
            export_page(page) if export else page,
            user_id=user_id,
            user_type=user_type,
            application_name=application_name,
            request_url=request_url,
            begin_time=begin_time,
            duration=duration,
            result_code=result_code,
        )
        return result.map(ApiAccessLogRespVO.of)

    @routes.route(
        "GET",
        "/infra/api-access-log/page",
        require_permission("infra:api-access-log:query"),
        summary="获得API 访问日志分页",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "beginTime": list[str] | None,
            "userId": int | None,
            "userType": int | None,
            "applicationName": str | None,
            "requestUrl": str | None,
            "duration": int | None,
            "resultCode": int | None,
        },
        result=PageResult[ApiAccessLogRespVO],
    )
    async def get_api_access_log_page(request: Request) -> Response:
        return success((await access_log_page(request, False)).to_wire())

    @routes.route(
        "GET",
        "/infra/api-access-log/export-excel",
        require_permission("infra:api-access-log:export"),
        summary="导出API 访问日志 Excel",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "beginTime": list[str] | None,
            "userId": int | None,
            "userType": int | None,
            "applicationName": str | None,
            "requestUrl": str | None,
            "duration": int | None,
            "resultCode": int | None,
        },
    )
    async def export_api_access_log_excel(request: Request) -> Response:
        """ApiAccessLogController#exportApiAccessLogExcel：API 访问日志.xls，工作表「数据」。"""
        result = await access_log_page(request, True)
        lookup = Dicts(dicts)
        sheet = Sheet("数据", *_ACCESS_LOG_HEADERS)
        for row in result.items:
            sheet.add(
                long(row.id),
                text(row.trace_id),
                long(row.user_id),
                await dict_cell(lookup, DICT_TYPE_USER_TYPE, row.user_type),
                text(row.application_name),
                text(row.request_method),
                text(row.request_url),
                text(row.request_params),
                text(row.response_body),
                text(row.user_ip),
                text(row.user_agent),
                text(row.operate_module),
                text(row.operate_name),
                await dict_cell(lookup, DICT_TYPE_OPERATE_TYPE, row.operate_type),
                date_time(row.begin_time),
                date_time(row.end_time),
                integer(row.duration),
                integer(row.result_code),
                text(row.result_msg),
            )
        return await write("API 访问日志.xls", sheet)


def _register_error_log(routes: RouteGroup, service: ApiLogService, dicts: DictApi) -> None:
    @routes.route(
        "PUT",
        "/infra/api-error-log/update-status",
        require_permission("infra:api-error-log:update-status"),
        summary="更新 API 错误日志的状态",
        query={"id": int, "processStatus": int},
        result=bool,
    )
    async def update_api_error_log_process(request: Request) -> Response:
        params = await Params.of(request)
        log_id = required_long(params, "id")
        process_status = required_int(params, "processStatus")
        scope = await tenant_scope(request)
        await service.update_api_error_log_process(scope, log_id, process_status, operator(request))
        return success(True)

    @routes.route(
        "GET",
        "/infra/api-error-log/get",
        require_permission("infra:api-error-log:query"),
        summary="获得 API 错误日志",
        query={"id": int},
        result=ApiErrorLogRespVO,
    )
    async def get_api_error_log(request: Request) -> Response:
        log_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_api_error_log(scope, log_id)
        return success(ApiErrorLogRespVO.of(row) if row is not None else None)

    async def error_log_page(request: Request, export: bool) -> PageResult[ApiErrorLogRespVO]:
        """@Valid ApiErrorLogPageReqVO，再取租户（判定权限）；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        user_id, user_type = binder.int64("userId"), binder.int32("userType")
        application_name, request_url = binder.string("applicationName"), binder.string("requestUrl")
        exception_time = binder.time_range("exceptionTime", FORMAT_FIRST)
        process_status = binder.int32("processStatus")
        binder.check()
        scope = await tenant_scope(request)
        result = await service.get_api_error_log_page(
            scope,
            export_page(page) if export else page,
            user_id=user_id,
            user_type=user_type,
            application_name=application_name,
            request_url=request_url,
            exception_time=exception_time,
            process_status=process_status,
        )
        return result.map(ApiErrorLogRespVO.of)

    @routes.route(
        "GET",
        "/infra/api-error-log/page",
        require_permission("infra:api-error-log:query"),
        summary="获得 API 错误日志分页",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "exceptionTime": list[str] | None,
            "processStatus": int | None,
            "userId": int | None,
            "userType": int | None,
            "applicationName": str | None,
            "requestUrl": str | None,
        },
        result=PageResult[ApiErrorLogRespVO],
    )
    async def get_api_error_log_page(request: Request) -> Response:
        return success((await error_log_page(request, False)).to_wire())

    @routes.route(
        "GET",
        "/infra/api-error-log/export-excel",
        require_permission("infra:api-error-log:export"),
        summary="导出 API 错误日志 Excel",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "exceptionTime": list[str] | None,
            "processStatus": int | None,
            "userId": int | None,
            "userType": int | None,
            "applicationName": str | None,
            "requestUrl": str | None,
        },
    )
    async def export_api_error_log_excel(request: Request) -> Response:
        """ApiErrorLogController#exportApiErrorLogExcel：API 错误日志.xls，工作表「数据」。处理用户编号在 Java VO
        里是 Integer，写数值单元格。"""
        result = await error_log_page(request, True)
        lookup = Dicts(dicts)
        sheet = Sheet("数据", *_ERROR_LOG_HEADERS)
        for row in result.items:
            sheet.add(
                long(row.id),
                text(row.trace_id),
                long(row.user_id),
                await dict_cell(lookup, DICT_TYPE_USER_TYPE, row.user_type),
                text(row.application_name),
                text(row.request_method),
                text(row.request_url),
                text(row.request_params),
                text(row.user_ip),
                text(row.user_agent),
                date_time(row.exception_time),
                text(row.exception_name),
                text(row.exception_message),
                text(row.exception_root_cause_message),
                text(row.exception_stack_trace),
                text(row.exception_class_name),
                text(row.exception_file_name),
                text(row.exception_method_name),
                integer(row.exception_line_number),
                await dict_cell(lookup, DICT_TYPE_API_ERROR_LOG_PROCESS_STATUS, row.process_status),
                date_time(row.process_time),
                integer(row.process_user_id),
                date_time(row.create_time),
            )
        return await write("API 错误日志.xls", sheet)
