//! 框架认证、权限、租户校验的 System 实现，对应 Java `OAuth2TokenApi`、`PermissionApi`、
//! `TenantFrameworkService`。

use yudao_framework::Result;
use yudao_framework::security::{BoxFuture, LoginUser, SecurityBackend};

use crate::Ctx;
use crate::oauth2::token;
use crate::permission::service as permission;
use crate::tenant::TenantService;

pub(crate) struct SystemSecurity(pub(crate) Ctx);

impl SecurityBackend for SystemSecurity {
    fn check_access_token<'a>(&'a self, access_token: &'a str) -> BoxFuture<'a, Result<LoginUser>> {
        Box::pin(token::check_access_token(&self.0, access_token))
    }

    fn has_any_permissions<'a>(
        &'a self,
        user: &'a LoginUser,
        tenant_id: Option<i64>,
        permissions: &'a [&'a str],
    ) -> BoxFuture<'a, Result<bool>> {
        Box::pin(async move {
            // 角色、授权都在用户所属租户内；上下文租户与用户租户不同的情况已被守卫拦截或按跨租户拒绝
            let tenant_id = tenant_id.unwrap_or(user.tenant_id);
            permission::has_any_permissions(
                &self.0.db,
                &yudao_framework::tenant::TenantCtx::Tenant(tenant_id),
                user.id,
                permissions,
            )
            .await
        })
    }

    fn valid_tenant(&self, tenant_id: i64) -> BoxFuture<'_, Result<()>> {
        Box::pin(async move { TenantService::new(&self.0).valid_tenant(tenant_id).await })
    }
}
