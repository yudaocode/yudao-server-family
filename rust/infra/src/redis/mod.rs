//! Redis 监控，对应 Java `RedisController` 与 `RedisConvert`。

pub(crate) mod handler;
mod monitor;

use axum::Router;
use axum::routing::get;
use yudao_framework::security::{Access, permission};

use crate::InfraCtx;

pub(crate) fn admin_router() -> Router<InfraCtx> {
    Access::AUTHENTICATED.apply(Router::new().route(
        "/infra/redis/get-monitor-info",
        get(permission(
            handler::get_redis_monitor_info,
            "infra:redis:get-monitor-info",
        )),
    ))
}
