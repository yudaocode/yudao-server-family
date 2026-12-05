//! 部门与岗位，对应 Java `controller.admin.dept`、`service.dept`。

#[allow(clippy::module_inception)] // 与 Java 分组对齐：dept 分组下的 dept 功能
pub(crate) mod dept;
pub(crate) mod post;

use axum::Router;

use crate::Ctx;

pub(crate) fn admin_router() -> Router<Ctx> {
    Router::new()
        .merge(dept::admin_router())
        .merge(post::admin_router())
}
