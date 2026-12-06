"""登录用户与安全后端协议，对应 Java LoginUser、SecurityFrameworkService、TenantFrameworkService。

framework 只定义 `SecurityBackend` 协议，令牌校验、权限判定与租户校验由 system 实现，在 `app.main` 装配注入。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Protocol

TOKEN_HEADER = "Authorization"
TOKEN_PARAMETER = "token"
TOKEN_TYPE = "Bearer"
TENANT_ID_HEADER = "tenant-id"
VISIT_TENANT_ID_HEADER = "visit-tenant-id"
VISIT_TENANT_PERMISSION = "system:tenant:visit"

# UserTypeEnum
USER_TYPE_MEMBER = 1
USER_TYPE_ADMIN = 2


@dataclass(frozen=True, slots=True)
class LoginUser:
    """当前登录用户。visit_tenant_id 为切换后的租户（TenantVisitContextInterceptor）。"""

    id: int
    user_type: int
    tenant_id: int
    expires_time: datetime
    scopes: tuple[str, ...] = ()
    info: dict[str, str] = field(default_factory=dict)
    visit_tenant_id: int | None = None

    @property
    def is_visiting(self) -> bool:
        return self.visit_tenant_id is not None

    def visiting(self, tenant_id: int | None) -> LoginUser:
        return replace(self, visit_tenant_id=tenant_id)


class SecurityBackend(Protocol):
    """framework 反向调用业务的入口。"""

    async def check_access_token(self, token: str) -> LoginUser:
        """校验访问令牌；不存在或过期时抛出 401 的 ServiceException，其它异常按系统异常处理。"""
        ...

    async def valid_tenant(self, tenant_id: int) -> None:
        """租户存在、未禁用、未过期；否则抛出对应的 ServiceException。"""
        ...

    async def has_any_permissions(self, user: LoginUser, tenant_id: int, permissions: tuple[str, ...]) -> bool:
        """用户在该租户内是否拥有任一权限。"""
        ...


def java_trim(value: str) -> str:
    """Java String#trim：去掉首尾不大于 U+0020 的字符。"""
    start, end = 0, len(value)
    while start < end and value[start] <= " ":
        start += 1
    while end > start and value[end - 1] <= " ":
        end -= 1
    return value[start:end]


def has_text(value: str | None) -> bool:
    """Spring StringUtils#hasText：含有非空白字符（Character#isWhitespace）。"""
    return value is not None and any(not _java_whitespace(ch) for ch in value)


def _java_whitespace(ch: str) -> bool:
    # Character#isWhitespace：Unicode 空格分隔符（不含不换行空格）以及 \t \n \u000B \f \r \u001C-\u001F
    if ch in "\t\n\u000b\f\r\u001c\u001d\u001e\u001f":
        return True
    return ch.isspace() and ch not in _NO_BREAK_SPACES


_NO_BREAK_SPACES = frozenset(chr(code) for code in (0x00A0, 0x2007, 0x202F, 0x0085))


def obtain_authorization(header: str | None, parameter: str | None) -> str | None:
    """SecurityFrameworkUtils#obtainAuthorization：请求头优先，为空再取参数；去掉 `Bearer ` 及之前的内容并 trim。

    没有令牌时返回 None。
    """
    token = header if header else parameter
    if not has_text(token):
        return None
    assert token is not None
    index = token.find(TOKEN_TYPE + " ")
    return java_trim(token[index + 7 :]) if index >= 0 else token
