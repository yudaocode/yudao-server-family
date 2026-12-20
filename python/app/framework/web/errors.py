"""异常处理，对应 Java GlobalExceptionHandler 与过滤器阶段的直接写出：

- ServiceException：HTTP 200，原样返回 code/msg；
- 未匹配的路由与方法不匹配（NoRoute / NoMethod，规则同 Go `web.RouteGroup`）：未登录 401（按路径放行的路径
  除外，见 RouteGroup.is_permit_all_path）；已登录或路径放行时
  `/admin-api`、`/app-api` 下先过 TenantSecurityWebFilter，再返回 404「请求地址不存在:路径」或 405；
  未匹配的路由还过切换租户的校验；
- 其它异常：记日志（只记方法与路径，不带查询串）后返回 HTTP 200、code 500「系统异常」。
"""

from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.framework.common.exception import (
    BAD_REQUEST,
    INTERNAL_SERVER_ERROR,
    METHOD_NOT_ALLOWED,
    NOT_FOUND,
    UNAUTHORIZED,
    ServiceException,
)
from app.framework.security import is_api_path
from app.framework.web.apilog import enter_mvc
from app.framework.web.apilog_middleware import submit_error_log
from app.framework.web.multipart import check_multipart
from app.framework.web.result import error
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authenticate, check_tenant, visit_tenant

logger = logging.getLogger(__name__)


async def _service_exception_handler(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, ServiceException)
    return error(exc.code, exc.msg)


async def _validation_handler(request: Request, exc: Exception) -> Response:
    # 路由不声明 FastAPI 参数，正常不会走到这里；兜底按参数错误返回
    return error(BAD_REQUEST.code, BAD_REQUEST.msg)


def _route_group(request: Request) -> RouteGroup:
    group: RouteGroup = request.app.state.route_group
    return group


async def _http_exception_handler(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, StarletteHTTPException)
    try:
        return await _unmatched(request, exc.status_code)
    except ServiceException as service:
        return error(service.code, service.msg)


async def _unmatched(request: Request, status: int) -> Response:
    path = request.url.path
    context = await authenticate(request)
    if context.user is None and not _route_group(request).is_permit_all_path(path):
        return error(UNAUTHORIZED.code, UNAUTHORIZED.msg)
    if is_api_path(path):
        await check_tenant(request, context, _route_group(request).is_tenant_ignore_path(path))
    # 过滤器阶段结束：404、405 经 GlobalExceptionHandler 返回，访问日志记结果码（没有处理器信息）
    enter_mvc(request.scope)
    # DispatcherServlet#checkMultipart 先于查找处理器（405、404）与切换租户校验
    check_multipart(request)
    if status == 405:
        return error(METHOD_NOT_ALLOWED.code, f"请求方法不正确:Request method '{request.method}' is not supported")
    if status == 404:
        await visit_tenant(request, context)
        return error(NOT_FOUND.code, "请求地址不存在:" + path.removeprefix("/"))
    return error(status, "请求失败")


def install_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ServiceException, _service_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)


class SystemExceptionMiddleware:
    """兜底：处理器与依赖里未处理的异常转成「系统异常」，响应已开始时只记日志。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:
            # 日志只记方法与路径，不带查询串（可能含令牌）
            logger.exception("系统异常", extra={"method": scope.get("method"), "path": scope.get("path")})
            if started:
                return
            # GlobalExceptionHandler#defaultExceptionHandler 写 API 错误日志（过滤器阶段的系统异常同样经
            # allExceptionHandler 写入）；结果码只在 Spring MVC 阶段记入访问日志
            submit_error_log(scope, exc)
            await error(INTERNAL_SERVER_ERROR.code, INTERNAL_SERVER_ERROR.msg)(scope, receive, send)
