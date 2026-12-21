//! 地区与 IP，对应 Java `module.system.controller.admin.ip.AreaController` 与
//! `controller.app.ip.AppAreaController`（模块名取 Java 的 `ip` 包）。数据来自 `yudao_framework::ip`。

pub(crate) mod handler;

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

/// 用户 App 端路由，由 server 挂到 `/app-api` 下。Java `AppAreaController#getAreaTree` 标注 `@PermitAll`，但
/// `TenantSecurityWebFilter` 仍要求租户（[`Access::PERMIT_ALL`]）。
pub(crate) fn app_router() -> Router<Ctx> {
    Access::PERMIT_ALL
        .apply(Router::new().route("/system/area/tree", get(handler::get_app_area_tree)))
}
