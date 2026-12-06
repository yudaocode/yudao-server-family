"""framework.security.SecurityBackend 的 system 实现：令牌校验、租户校验与权限判定。"""

from __future__ import annotations

from app.framework.datapermission import DeptDataPermission
from app.framework.security import LoginUser
from app.framework.tenant import TenantScope
from app.system.oauth2.token_service import OAuth2TokenService
from app.system.permission.service import PermissionService
from app.system.tenant.service import TenantService


class SystemSecurityBackend:
    def __init__(self, tokens: OAuth2TokenService, tenants: TenantService, permissions: PermissionService) -> None:
        self._tokens = tokens
        self._tenants = tenants
        self._permissions = permissions

    async def check_access_token(self, token: str) -> LoginUser:
        return await self._tokens.check_access_token(token)

    async def valid_tenant(self, tenant_id: int) -> None:
        await self._tenants.valid_tenant(tenant_id)

    async def has_any_permissions(self, user: LoginUser, tenant_id: int, permissions: tuple[str, ...]) -> bool:
        """权限在当前租户内判定（PermissionServiceImpl#hasAnyPermissions 查的是 TenantContextHolder 的租户）。"""
        return await self._permissions.has_any_permissions(TenantScope.of(tenant_id), user.id, permissions)

    async def get_dept_data_permission(self, tenant_id: int, user_id: int) -> DeptDataPermission:
        return await self._permissions.get_dept_data_permission(TenantScope.of(tenant_id), user_id)
