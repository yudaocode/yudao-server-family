//! 权限（角色、菜单、授权），对应 Java `controller.admin.permission`、`service.permission`。

mod dto;
mod handler;
pub(crate) mod menu;
pub(crate) mod role;
pub(crate) mod service;

use axum::Router;

use crate::Ctx;

pub(crate) fn admin_router() -> Router<Ctx> {
    Router::new()
        .merge(handler::admin_router())
        .merge(role::admin_router())
        .merge(menu::admin_router())
}
