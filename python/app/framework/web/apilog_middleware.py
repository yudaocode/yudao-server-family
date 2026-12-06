"""API 访问日志中间件与错误日志的写入，对应 Java CacheRequestBodyFilter、ApiAccessLogFilter（在 TenantContextWebFilter
里层、Spring Security 外层）与 GlobalExceptionHandler#createExceptionLog：

- 缓存 JSON 请求体（Content-Type 以 application/json 开头，不区分大小写），读入后原样交给后面的处理，供访问日志与
  错误日志读取；表单请求同样先读出请求体以取参数表；
- `/admin-api`、`/app-api` 下的请求在进入之前取参数表与请求体，结束后写访问日志；
- 系统异常（SystemExceptionMiddleware）时写错误日志。
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from urllib.parse import parse_qsl

from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.framework.apilog.dispatcher import AccessLog, ErrorLog
from app.framework.apilog.exception import exception_columns
from app.framework.apilog.params import ParamMap, access_request_params, error_request_params
from app.framework.apilog.routes import family_sanitize_keys, operate_type_of
from app.framework.security import TENANT_ID_HEADER
from app.framework.web.apilog import (
    ApiLogConfig,
    ApiLogState,
    api_log_state,
    attach_api_log_state,
    matched_pattern,
)
from app.framework.web.body import MAX_BODY_BYTES
from app.framework.web.multipart import multipart_form
from app.framework.web.request import (
    FORM_MAX_POST_SIZE,
    Params,
    client_ip,
    form_body_pairs,
    reads_form_body,
    user_agent,
)
from app.framework.web.security import SecurityContext, expected_user_type, is_api_path, parse_long_header

logger = logging.getLogger(__name__)


async def _buffer(receive: Receive, limit: int) -> tuple[bytes, bool, Receive]:
    """读入请求体（超过 limit 即停），返回已读的字节、是否读完，以及先重放这些字节、再接着读原始流的 receive。"""
    chunks: list[bytes] = []
    size = 0
    more = True
    pending: Message | None = None
    while more and size <= limit:
        message = await receive()
        if message["type"] != "http.request":
            pending = message
            break
        chunk: bytes = message.get("body", b"")
        chunks.append(chunk)
        size += len(chunk)
        more = bool(message.get("more_body", False))
    buffered = b"".join(chunks)
    replay: list[Message] = [{"type": "http.request", "body": buffered, "more_body": more or pending is not None}]
    if pending is not None:
        replay.append(pending)

    async def replaying() -> Message:
        if replay:
            return replay.pop(0)
        return await receive()

    return buffered, not more and pending is None, replaying


def _request_uri(scope: Scope) -> str:
    """HttpServletRequest#getRequestURI：请求行里的路径，不含查询串、不解码。"""
    raw: bytes | None = scope.get("raw_path")
    if raw:
        path = raw.decode("latin-1").partition("?")[0]
        if path.startswith("/"):
            return path
    return str(scope.get("path", ""))


def _security(scope: Scope) -> SecurityContext | None:
    value = (scope.get("state") or {}).get("yudao_security")
    return value if isinstance(value, SecurityContext) else None


def _user_id_and_type(scope: Scope, context: SecurityContext | None) -> tuple[int, int]:
    """WebFrameworkUtils#getLoginUserId、getLoginUserType：令牌认证成功后的登录用户；匿名时用户编号为 0，类型按路径
    前缀（/admin-api 管理员、/app-api 会员，其它为 0）。"""
    if context is not None and context.user is not None:
        return context.user.id, context.user.user_type
    return 0, expected_user_type(str(scope.get("path", ""))) or 0


def _current_tenant(scope: Scope, context: SecurityContext | None) -> int | None:
    """当前租户：认证之后取请求的租户上下文（切换租户后是访问的租户），还没认证时取 tenant-id 请求头
    （TenantContextWebFilter）。"""
    if context is not None:
        return context.tenant_id
    return parse_long_header(Headers(scope=scope).get(TENANT_ID_HEADER))


def _sanitize_keys(scope: Scope, state: ApiLogState) -> tuple[str, ...]:
    """在默认敏感键之外再删的键：匹配到处理器后用其 @ApiAccessLog(sanitizeKeys)（已合入有意多删的键）；过滤器阶段
    提前结束或没有匹配到路由时只取有意多删的键。"""
    if state.route is not None:
        return state.route.sanitize_keys
    return family_sanitize_keys(scope["method"], matched_pattern(scope), str(scope.get("path", "")))


class ApiLogMiddleware:
    """放在 CORS 之后、系统异常兜底之前（Go 参照的 APILog 中间件位置）。"""

    def __init__(self, app: ASGIApp, config: ApiLogConfig) -> None:
        self.app = app
        self.config = config

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        dispatcher = self.config.dispatcher
        if scope["type"] != "http" or dispatcher is None:
            await self.app(scope, receive, send)
            return
        begin = datetime.now(UTC)
        started = time.monotonic()
        headers = Headers(scope=scope)
        method: str = scope["method"]
        content_type = headers.get("content-type")
        body: bytes | None = None
        # 与 Params.of 相同的查询串解析
        pairs = parse_qsl(Request(scope).url.query, keep_blank_values=True)
        declared = headers.get("content-length")
        too_large = declared is not None and declared.isdigit() and int(declared) > MAX_BODY_BYTES
        if (content_type or "").lower().startswith("application/json") and not too_large:
            # 声明的长度超过上限时不缓存（路由按请求体过大拒绝），不先读入内存
            buffered, complete, receive = await _buffer(receive, MAX_BODY_BYTES)
            if complete and len(buffered) <= MAX_BODY_BYTES:
                body = buffered
        elif reads_form_body(method, content_type, headers.get("content-length")):
            buffered, complete, receive = await _buffer(receive, FORM_MAX_POST_SIZE)
            if complete:
                pairs.extend(form_body_pairs(buffered, method, content_type))
        else:
            # multipart 已由外层的 MultipartMiddleware 解析，失败时没有请求体参数
            form = multipart_form(scope)
            if form is not None:
                pairs.extend(form.pairs)
        # 提前取参数（ApiAccessLogFilter#doFilterInternal，PUT 等的表单已由 FormContentFilter 包装），并作为本请求的
        # Servlet 参数表供路由复用
        params = Params.cache(scope.setdefault("state", {}), pairs)
        state = ApiLogState(self.config, dispatcher, ParamMap(params.items()), body)
        attach_api_log_state(scope, state)
        if not self.config.access_log_enable or not is_api_path(str(scope.get("path", ""))):
            await self.app(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            try:
                _submit_access_log(scope, state, begin, started)
            except Exception:
                # 组装或入队失败只记日志，保留业务响应与原异常
                extra = {"method": method, "path": scope.get("path")}
                logger.error("组装 API 访问日志失败", extra=extra, exc_info=True)


def _submit_access_log(scope: Scope, state: ApiLogState, begin: datetime, started: float) -> None:
    route = state.route
    if route is not None and route.disabled:
        return
    context = _security(scope)
    user_id, user_type = _user_id_and_type(scope, context)
    end = datetime.now(UTC)
    method: str = scope["method"]
    request = Request(scope)
    result_code, result_msg = state.result if state.result is not None else (0, "")
    request_params = None
    if route is None or not route.request_disabled:
        request_params = access_request_params(state.params, state.body, _sanitize_keys(scope, state))
    # TenantVisitContextInterceptor#afterCompletion 换回用户自己的租户之后才写访问日志
    tenant_id = _current_tenant(scope, context)
    if context is not None and context.user is not None and context.user.is_visiting:
        tenant_id = context.user.tenant_id
    state.dispatcher.submit_access(
        AccessLog(
            user_id=user_id,
            user_type=user_type,
            request_method=method,
            request_url=_request_uri(scope),
            request_params=request_params,
            user_ip=client_ip(request),
            user_agent=user_agent(request),
            operate_module=(route.module or None) if route is not None else None,
            operate_name=(route.name or None) if route is not None else None,
            operate_type=operate_type_of(route, method) if route is not None else None,
            begin_time=begin,
            end_time=end,
            duration=int((time.monotonic() - started) * 1000),
            result_code=result_code,
            result_msg=result_msg,
            tenant_id=tenant_id or 0,
        )
    )


def submit_error_log(scope: Scope, error: BaseException) -> None:
    """GlobalExceptionHandler#createExceptionLog：系统异常时写错误日志，租户取当时的租户（切换租户后是访问的租户）。
    组装或入队失败只记日志，不影响「系统异常」响应。"""
    try:
        _submit_error_log(scope, error)
    except Exception:
        extra = {"method": scope.get("method"), "path": scope.get("path")}
        logger.error("组装 API 错误日志失败", extra=extra, exc_info=True)


def _submit_error_log(scope: Scope, error: BaseException) -> None:
    state = api_log_state(scope)
    if state is None:
        return
    context = _security(scope)
    user_id, user_type = _user_id_and_type(scope, context)
    columns = exception_columns(error)
    request = Request(scope)
    state.dispatcher.submit_error(
        ErrorLog(
            user_id=user_id,
            user_type=user_type,
            request_method=scope["method"],
            request_url=_request_uri(scope),
            request_params=error_request_params(state.params, state.body, _sanitize_keys(scope, state)),
            user_ip=client_ip(request),
            user_agent=user_agent(request),
            exception_time=datetime.now(UTC),
            exception_name=columns.name,
            exception_message=columns.message,
            exception_root_cause_message=columns.root_cause_message,
            exception_stack_trace=columns.stack_trace,
            exception_class_name=columns.class_name,
            exception_file_name=columns.file_name,
            exception_method_name=columns.method_name,
            exception_line_number=columns.line_number,
            operator=context.user.id if context is not None and context.user is not None else None,
            tenant_id=_current_tenant(scope, context) or 0,
        )
    )
