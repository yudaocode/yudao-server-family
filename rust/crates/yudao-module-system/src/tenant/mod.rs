//! 租户分组，对应 Java `controller.admin.tenant`：租户与租户套餐。

pub(crate) mod package;
// 与 Java 分组对齐：tenant 分组下的 tenant 功能
#[allow(clippy::module_inception)]
pub(crate) mod tenant;

use axum::Router;

use crate::Ctx;
pub(crate) use tenant::TenantService;

pub(crate) fn admin_router() -> Router<Ctx> {
    Router::new()
        .merge(tenant::admin_router())
        .merge(package::admin_router())
}
