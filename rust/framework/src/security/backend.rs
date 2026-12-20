//! 由业务模块实现的认证与授权后端：令牌校验、权限判定、租户校验由 system 实现，server 注入。

use std::future::Future;
use std::pin::Pin;
use std::sync::Arc;

use super::context::LoginUser;
use crate::common::exception::Result;

pub type BoxFuture<'a, T> = Pin<Box<dyn Future<Output = T> + Send + 'a>>;

/// 由业务模块实现的认证与授权能力。
pub trait SecurityBackend: Send + Sync + 'static {
    /// 校验访问令牌。令牌不存在或已过期时返回业务错误，由调用方按匿名处理。
    fn check_access_token<'a>(&'a self, token: &'a str) -> BoxFuture<'a, Result<LoginUser>>;

    /// 是否拥有任一权限，对应 `PermissionService#hasAnyPermissions`。
    fn has_any_permissions<'a>(
        &'a self,
        user: &'a LoginUser,
        tenant_id: Option<i64>,
        permissions: &'a [&'a str],
    ) -> BoxFuture<'a, Result<bool>>;

    /// 校验租户合法（存在、启用、未过期），对应 `TenantFrameworkService#validTenant`。
    fn valid_tenant(&self, tenant_id: i64) -> BoxFuture<'_, Result<()>>;
}

#[derive(Clone)]
pub struct Security(pub(super) Arc<dyn SecurityBackend>);

impl Security {
    pub fn new(backend: impl SecurityBackend) -> Self {
        Self(Arc::new(backend))
    }

    /// 重新校验令牌（长连接心跳用）。
    pub(crate) async fn check_access_token(&self, token: &str) -> Result<LoginUser> {
        self.0.check_access_token(token).await
    }
}
