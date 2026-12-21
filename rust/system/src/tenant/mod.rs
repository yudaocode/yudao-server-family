//! 租户分组，对应 Java `controller.admin.tenant`：租户（`TenantController`、`TenantService`、`TenantMapper`）
//! 与租户套餐（`package`）。

mod dto;
pub(crate) mod handler;
pub(crate) mod package;
pub(crate) mod repo;
pub(crate) mod service;

use axum::Router;

use crate::Ctx;
pub(crate) use handler::app_router;
pub(crate) use service::TenantService;

pub(crate) fn admin_router() -> Router<Ctx> {
    Router::new()
        .merge(handler::admin_router())
        .merge(package::admin_router())
}
