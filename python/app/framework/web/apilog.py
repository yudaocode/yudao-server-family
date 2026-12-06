"""一次请求里 API 访问日志与错误日志用到的请求属性（Java 的 request attribute），放在 ASGI scope 的 state 里，
由中间件（`apilog_middleware.py`）创建，路由守卫、统一响应与异常处理更新。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from starlette.types import Scope

from app.framework.apilog.dispatcher import ApiLogDispatcher
from app.framework.apilog.params import ParamMap
from app.framework.apilog.routes import UNKNOWN_ROUTE, Route, lookup_route

_STATE_KEY = "yudao_api_log"


@dataclass(frozen=True, slots=True)
class ApiLogConfig:
    # 异步写入；None 时两种日志都不记
    dispatcher: ApiLogDispatcher | None
    # yudao.access-log.enable（Java 缺省开启，固定 Java 的 local profile 关闭）；错误日志没有开关
    access_log_enable: bool = True


@dataclass(slots=True)
class ApiLogState:
    config: ApiLogConfig
    dispatcher: ApiLogDispatcher
    # Servlet 参数表（查询串与表单体参数）
    params: ParamMap
    # 缓存的 JSON 请求体（CacheRequestBodyFilter），非 JSON 请求或超出上限时为 None
    body: bytes | None = None
    # 已过过滤器阶段（认证、Spring Security 登录要求、TenantSecurityWebFilter），进入 Spring MVC
    in_mvc: bool = False
    # 匹配到的处理器（ApiAccessLogInterceptor 设置的 HANDLER_METHOD）与路由路径；过滤器阶段结束或未匹配路由时为 None
    route: Route | None = None
    pattern: str | None = None
    # 经统一响应写出的 CommonResult（GlobalResponseBodyHandler 设置的 common_result）；过滤器直接写出的错误响应不设置
    result: tuple[int, str] | None = None


def api_log_state(scope: Scope) -> ApiLogState | None:
    state: dict[str, Any] = scope.get("state") or {}
    value = state.get(_STATE_KEY)
    return value if isinstance(value, ApiLogState) else None


def attach_api_log_state(scope: Scope, state: ApiLogState) -> None:
    scope.setdefault("state", {})[_STATE_KEY] = state


def matched_pattern(scope: Scope) -> str | None:
    """匹配到的路由路径（含前缀）。方法不匹配（405）时 FastAPI 也在 scope 里放了路由，按没有处理器处理。"""
    route = scope.get("route")
    pattern = getattr(route, "path", None)
    methods = getattr(route, "methods", None) or ()
    if isinstance(pattern, str) and scope.get("method") in methods:
        return pattern
    return None


def enter_mvc(scope: Scope) -> None:
    """过滤器阶段结束、进入 Spring MVC：之后的统一响应记结果码；匹配到路由时记下处理器（ApiAccessLogInterceptor
    先于 TenantVisitContextInterceptor 执行，所以切换租户失败时访问日志已有处理器信息）。"""
    state = api_log_state(scope)
    if state is None:
        return
    state.in_mvc = True
    pattern = matched_pattern(scope)
    if pattern is not None:
        state.pattern = pattern
        state.route = lookup_route(scope["method"], pattern) or UNKNOWN_ROUTE


def record_result(scope: Scope, code: int, msg: str) -> None:
    """统一响应写出 CommonResult 时记下结果码（GlobalResponseBodyHandler#beforeBodyWrite）；过滤器阶段直接写出的
    错误响应（ServletUtils#writeJSON）不记。"""
    state = api_log_state(scope)
    if state is not None and state.in_mvc:
        state.result = (code, msg)
