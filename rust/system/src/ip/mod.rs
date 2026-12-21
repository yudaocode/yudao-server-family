//! 地区与 IP，对应 Java `module.system.controller.admin.ip.AreaController` 与
//! `controller.app.ip.AppAreaController`（模块名取 Java 的 `ip` 包）。数据来自 `yudao_framework::ip`。

mod handler;

use axum::Router;
use axum::extract::Request;
use axum::middleware::{Next, from_fn};
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use yudao_framework::Error;
use yudao_framework::common::exception::global;
use yudao_framework::security::{Access, LoginUser};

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
    let router = Access::PERMIT_ALL
        .apply(Router::new().route("/system/area/tree", get(handler::get_app_area_tree)));
    // 后加的层在外层先执行：令牌校验先于租户校验
    router.route_layer(from_fn(reject_admin_token))
}

/// Java `TokenAuthenticationFilter` 按 URL 前缀推断 `/app-api` 的用户类型为会员，令牌的用户类型不符时抛
/// `AccessDeniedException`（403）。基线 Mini 版没有会员模块，全局认证层只放行管理员令牌（其它类型已在那里
/// 返回 403），所以 `/app-api` 上带了有效令牌的请求一律是管理员令牌，直接拒绝；令牌无效按匿名处理。
async fn reject_admin_token(request: Request, next: Next) -> Response {
    if request.extensions().get::<LoginUser>().is_some() {
        return Error::service(global::FORBIDDEN).into_response();
    }
    next.run(request).await
}
