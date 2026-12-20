"""管理后台 - API 访问日志、API 错误日志，对应 Java ApiAccessLogController、ApiErrorLogController。

导出 Excel 不在本阶段。
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.security import require_permission
from app.framework.web.params import FORMAT_FIRST, QueryBinder, required_int, required_long
from app.framework.web.request import Params
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import operator, tenant_scope
from app.infra.logger.schemas import ApiAccessLogRespVO, ApiErrorLogRespVO
from app.infra.logger.service import ApiLogService


def register(routes: RouteGroup, service: ApiLogService) -> None:
    @routes.route(
        "GET",
        "/infra/api-access-log/get",
        require_permission("infra:api-access-log:query"),
        summary="获得 API 访问日志",
    )
    async def get_api_access_log(request: Request) -> Response:
        log_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_api_access_log(scope, log_id)
        return success(ApiAccessLogRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/infra/api-access-log/page",
        require_permission("infra:api-access-log:query"),
        summary="获得API 访问日志分页",
    )
    async def get_api_access_log_page(request: Request) -> Response:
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
            page,
            user_id=user_id,
            user_type=user_type,
            application_name=application_name,
            request_url=request_url,
            begin_time=begin_time,
            duration=duration,
            result_code=result_code,
        )
        return success(result.map(ApiAccessLogRespVO.of).to_wire())

    @routes.route(
        "PUT",
        "/infra/api-error-log/update-status",
        require_permission("infra:api-error-log:update-status"),
        summary="更新 API 错误日志的状态",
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
    )
    async def get_api_error_log(request: Request) -> Response:
        log_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_api_error_log(scope, log_id)
        return success(ApiErrorLogRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/infra/api-error-log/page",
        require_permission("infra:api-error-log:query"),
        summary="获得 API 错误日志分页",
    )
    async def get_api_error_log_page(request: Request) -> Response:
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
            page,
            user_id=user_id,
            user_type=user_type,
            application_name=application_name,
            request_url=request_url,
            exception_time=exception_time,
            process_status=process_status,
        )
        return success(result.map(ApiErrorLogRespVO.of).to_wire())
