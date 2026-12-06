"""认证与租户守卫，按 Java 的处理顺序：

TenantContextWebFilter（tenant-id 请求头）→ TokenAuthenticationFilter（访问令牌，无效按匿名）→ Spring Security
登录要求（401）→ TenantSecurityWebFilter（越权 403、未传租户 400、租户无效按业务错误）→
TenantVisitContextInterceptor（visit-tenant-id）→ 参数绑定与校验（400）→ @PreAuthorize（403）。

权限码在 router 绑定完参数后由 `authorize()` 判定（`tenant_scope()` 会先调用它），与 Spring MVC 先校验参数、
再进方法拦截器的顺序一致。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from starlette.requests import Request

from app.framework.exception import FORBIDDEN, UNAUTHORIZED, ServiceException
from app.framework.security import (
    TENANT_ID_HEADER,
    TOKEN_HEADER,
    TOKEN_PARAMETER,
    USER_TYPE_ADMIN,
    USER_TYPE_MEMBER,
    VISIT_TENANT_ID_HEADER,
    VISIT_TENANT_PERMISSION,
    LoginUser,
    SecurityBackend,
    obtain_authorization,
)
from app.framework.tenant import TenantScope
from app.framework.web.request import Params

logger = logging.getLogger(__name__)

TENANT_FORBIDDEN = ServiceException(FORBIDDEN.code, "您无权访问该租户的数据")
TENANT_MISSING = ServiceException(400, "请求的租户标识未传递，请进行排查")
VISIT_FORBIDDEN = ServiceException(FORBIDDEN.code, "您无权切换租户")

# yudao.tenant.ignore-visit-urls：`/admin-api/system/user/profile/**`、`/admin-api/system/auth/**`
# （`/**` 也匹配前缀本身）
_IGNORE_VISIT_PREFIXES = ("/admin-api/system/user/profile", "/admin-api/system/auth")


@dataclass(frozen=True, slots=True)
class Access:
    """路由的访问规则：是否免登录（@PermitAll）、是否忽略租户（@TenantIgnore）与权限码（@PreAuthorize）。"""

    permit_all: bool = False
    tenant_ignore: bool = False
    permissions: tuple[str, ...] = ()


AUTHENTICATED = Access()
PERMIT_ALL = Access(permit_all=True)
PERMIT_ALL_TENANT_IGNORE = Access(permit_all=True, tenant_ignore=True)


def require_permission(*permissions: str) -> Access:
    """需要登录并拥有任一权限码，对应 `@PreAuthorize("@ss.hasAnyPermissions(...)")`。"""
    return Access(permissions=permissions)


@dataclass(slots=True)
class SecurityContext:
    """一次请求的认证与租户状态，存放在 `request.state.yudao_security`。"""

    backend: SecurityBackend
    tenant_id: int | None
    user: LoginUser | None
    ignore_tenant: bool = False
    pending_permissions: tuple[str, ...] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def parse_long_header(value: str | None) -> int | None:
    """请求头里的编号，非整数按未传处理。"""
    if not value:
        return None
    text = value
    digits = text[1:] if text[:1] in "+-" else text
    if not digits.isascii() or not digits.isdigit():
        return None
    number = int(text)
    return number if -(2**63) <= number < 2**63 else None


def expected_user_type(path: str) -> int | None:
    """WebFrameworkUtils#getLoginUserType：按路径前缀推断用户类型；其它路径不推断。"""
    if path.startswith("/admin-api"):
        return USER_TYPE_ADMIN
    if path.startswith("/app-api"):
        return USER_TYPE_MEMBER
    return None


def is_api_path(path: str) -> bool:
    return path.startswith("/admin-api") or path.startswith("/app-api")


async def obtain_token(request: Request) -> str | None:
    """SecurityFrameworkUtils#obtainAuthorization：`Authorization` 请求头优先，为空再按 Servlet getParameter 取
    `token` 参数（同名参数取第一个，不认 `token[]`）。"""
    header = request.headers.get(TOKEN_HEADER)
    parameter = None
    if not header:
        parameter = (await Params.of(request)).first(TOKEN_PARAMETER)
    return obtain_authorization(header, parameter)


async def authenticate(request: Request) -> SecurityContext:
    """TenantContextWebFilter + TokenAuthenticationFilter；同一请求只执行一次。"""
    existing: SecurityContext | None = getattr(request.state, "yudao_security", None)
    if existing is not None:
        return existing
    backend: SecurityBackend = request.app.state.security_backend
    context = SecurityContext(
        backend=backend, tenant_id=parse_long_header(request.headers.get(TENANT_ID_HEADER)), user=None
    )
    request.state.yudao_security = context
    token = await obtain_token(request)
    if token:
        try:
            user = await backend.check_access_token(token)
        except ServiceException:
            # 令牌不存在或过期：免登录接口照常访问，受保护接口由守卫返回 401
            user = None
        if user is not None:
            expected = expected_user_type(request.url.path)
            if expected is not None and user.user_type != expected:
                raise ServiceException.of(FORBIDDEN)
            context.user = user.visiting(None)
    return context


async def check_tenant(request: Request, context: SecurityContext, ignore: bool) -> None:
    """TenantSecurityWebFilter#doFilterInternal。"""
    user = context.user
    if user is not None:
        if context.tenant_id is None:
            context.tenant_id = user.tenant_id
        elif context.tenant_id != user.tenant_id:
            logger.error(
                "越权访问租户",
                extra={
                    "userTenant": user.tenant_id,
                    "userId": user.id,
                    "tenantId": context.tenant_id,
                    "path": request.url.path,
                },
            )
            raise TENANT_FORBIDDEN
    if ignore:
        context.ignore_tenant = True
        return
    if context.tenant_id is None:
        logger.error("未传递租户编号", extra={"path": request.url.path})
        raise TENANT_MISSING
    await context.backend.valid_tenant(context.tenant_id)


async def visit_tenant(request: Request, context: SecurityContext) -> None:
    """TenantVisitContextInterceptor#preHandle：visit-tenant-id 与当前租户不同、路径不在排除列表时要求
    system:tenant:visit，之后切换到目标租户并跳过权限码校验。与 Java 一致，不校验目标租户是否存在、启用或过期。
    """
    user = context.user
    if user is None:
        return
    visit = parse_long_header(request.headers.get(VISIT_TENANT_ID_HEADER))
    if visit is None or visit == context.tenant_id:
        return
    path = request.url.path
    if any(path == prefix or path.startswith(prefix + "/") for prefix in _IGNORE_VISIT_PREFIXES):
        return
    if context.tenant_id is None:
        raise RuntimeError("切换租户时 TenantContextHolder 不存在租户编号")
    if not await context.backend.has_any_permissions(user, context.tenant_id, (VISIT_TENANT_PERMISSION,)):
        raise VISIT_FORBIDDEN
    context.user = user.visiting(visit)
    context.tenant_id = visit


class Guard:
    """路由守卫（FastAPI 依赖），按 Java 的顺序检查登录、租户与切换租户，并登记待判定的权限码。"""

    def __init__(self, access: Access) -> None:
        self.access = access

    async def __call__(self, request: Request) -> None:
        context = await authenticate(request)
        if not self.access.permit_all and context.user is None:
            raise ServiceException.of(UNAUTHORIZED)
        await check_tenant(request, context, self.access.tenant_ignore)
        await visit_tenant(request, context)
        if self.access.permissions and context.user is not None and not context.user.is_visiting:
            context.pending_permissions = self.access.permissions


def security_context(request: Request) -> SecurityContext:
    context: SecurityContext | None = getattr(request.state, "yudao_security", None)
    if context is None:
        raise RuntimeError("请求没有经过路由守卫")
    return context


async def authorize(request: Request) -> None:
    """判定路由登记的权限码（@PreAuthorize），router 绑定完参数后调用；同一请求只判定一次。"""
    context = security_context(request)
    permissions = context.pending_permissions
    if permissions is None:
        return
    context.pending_permissions = None
    user = context.user
    if user is None or context.tenant_id is None:
        raise ServiceException.of(FORBIDDEN)
    if not await context.backend.has_any_permissions(user, context.tenant_id, permissions):
        logger.warning("没有该操作权限", extra={"userId": user.id, "path": request.url.path})
        raise ServiceException.of(FORBIDDEN)


async def tenant_scope(request: Request) -> TenantScope:
    """当前请求的租户作用域：@TenantIgnore 的路由为忽略租户；需要租户却没有时返回 400。"""
    await authorize(request)
    context = security_context(request)
    if context.ignore_tenant:
        return TenantScope.ignore("@TenantIgnore 接口")
    if context.tenant_id is None:
        raise TENANT_MISSING
    return TenantScope.of(context.tenant_id)


def login_user(request: Request) -> LoginUser | None:
    return security_context(request).user


def ant_match(pattern: str, path: str) -> bool:
    """AntPathMatcher#match 在登记路由用到的写法上的语义：按 `/` 分段、忽略空段，字面段逐段相等，`{参数}` 匹配一个
    非空段；段都匹配时要求两者是否以 `/` 结尾一致。"""
    if pattern.startswith("/") != path.startswith("/"):
        return False
    pattern_parts = [part for part in pattern.split("/") if part]
    path_parts = [part for part in path.split("/") if part]
    if len(pattern_parts) != len(path_parts):
        return False
    for expected, actual in zip(pattern_parts, path_parts, strict=True):
        if expected.startswith("{") and expected.endswith("}"):
            continue
        if expected != actual:
            return False
    return pattern.endswith("/") == path.endswith("/")
