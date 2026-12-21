//! SSE 辅助接口，对应 Java `module.infra.controller.admin.sse.SseController`。
//! 连接管理在 `yudao_framework::sse`。

pub(crate) mod handler;

use axum::Router;
use axum::routing::{get, post};
use yudao_framework::security::{Access, permission};

use crate::InfraCtx;

pub(crate) fn admin_router() -> Router<InfraCtx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route("/infra/sse/get-config", get(handler::get_sse_config))
            .route(
                "/infra/sse/send-demo",
                post(permission(handler::send_demo_message, "infra:sse:send")),
            ),
    )
}
