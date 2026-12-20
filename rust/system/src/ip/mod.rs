//! 地区与 IP，对应 Java `module.system.controller.admin.ip.AreaController`（模块名取 Java 的 `ip` 包）。数据来自
//! `yudao_framework::ip`。

mod handler;

use axum::Router;
use axum::routing::get;
use yudao_framework::security::Access;

use crate::Ctx;

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route("/system/area/tree", get(handler::get_area_tree))
            .route("/system/area/get-by-ip", get(handler::get_area_by_ip)),
    )
}
