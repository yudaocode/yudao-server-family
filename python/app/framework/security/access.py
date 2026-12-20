"""路由的访问规则与路径判定，对应 Java `@PermitAll`、`@TenantIgnore`、`@PreAuthorize` 与 AntPathMatcher 的用法。

守卫按这些规则检查登录、租户与权限码，见 app.framework.web.security。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.framework.security.backend import USER_TYPE_ADMIN, USER_TYPE_MEMBER


@dataclass(frozen=True, slots=True)
class Access:
    """路由的访问规则：是否免登录（@PermitAll）、是否忽略租户（@TenantIgnore）与权限码（@PreAuthorize）。

    path_permit_all：路径另由模块的 SecurityConfiguration 按路径放行、不限方法（如 Infra 的
    `/admin-api/infra/file/*/get/**`），HEAD 与未登记的方法（405）同样免登录。
    """

    permit_all: bool = False
    tenant_ignore: bool = False
    permissions: tuple[str, ...] = ()
    path_permit_all: bool = False


AUTHENTICATED = Access()
PERMIT_ALL = Access(permit_all=True)
PERMIT_ALL_TENANT_IGNORE = Access(permit_all=True, tenant_ignore=True)
PATH_PERMIT_ALL_TENANT_IGNORE = Access(permit_all=True, tenant_ignore=True, path_permit_all=True)


def require_permission(*permissions: str) -> Access:
    """需要登录并拥有任一权限码，对应 `@PreAuthorize("@ss.hasAnyPermissions(...)")`。"""
    return Access(permissions=permissions)


def expected_user_type(path: str) -> int | None:
    """WebFrameworkUtils#getLoginUserType：按路径前缀推断用户类型；其它路径不推断。"""
    if path.startswith("/admin-api"):
        return USER_TYPE_ADMIN
    if path.startswith("/app-api"):
        return USER_TYPE_MEMBER
    return None


def is_api_path(path: str) -> bool:
    return path.startswith("/admin-api") or path.startswith("/app-api")


def ant_match(pattern: str, path: str) -> bool:
    """AntPathMatcher#match 在登记路由用到的写法上的语义：按 `/` 分段、忽略空段，字面段逐段相等，`{参数}` 匹配一个
    非空段；段都匹配时要求两者是否以 `/` 结尾一致。结尾的 `**` 匹配零个或多个段（`/a/**` 也匹配 `/a`、`/a/`）。"""
    if pattern.startswith("/") != path.startswith("/"):
        return False
    pattern_parts = [part for part in pattern.split("/") if part]
    path_parts = [part for part in path.split("/") if part]
    if pattern_parts and pattern_parts[-1] == "**":
        prefix = pattern_parts[:-1]
        if len(path_parts) < len(prefix):
            return False
        return all(
            (expected.startswith("{") and expected.endswith("}")) or expected == actual
            for expected, actual in zip(prefix, path_parts, strict=False)
        )
    if len(pattern_parts) != len(path_parts):
        return False
    for expected, actual in zip(pattern_parts, path_parts, strict=True):
        if expected.startswith("{") and expected.endswith("}"):
            continue
        if expected != actual:
            return False
    return pattern.endswith("/") == path.endswith("/")
