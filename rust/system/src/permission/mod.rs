//! 权限（角色、菜单、授权），对应 Java `controller.admin.permission`、`service.permission`。
//!
//! 角色、菜单与权限判定共用本层的 `service`；授权分配的接口与写入在 `grant`。

pub(crate) mod grant;
pub(crate) mod menu;
pub(crate) mod role;
pub(crate) mod service;

use axum::Router;

use crate::Ctx;

pub(crate) fn admin_router() -> Router<Ctx> {
    Router::new()
        .merge(grant::admin_router())
        .merge(role::admin_router())
        .merge(menu::admin_router())
}
