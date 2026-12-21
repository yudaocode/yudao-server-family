//! 拦截声明了限流的路由，对应 Java `RateLimiterAspect`。

use axum::extract::Request;
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};

use super::RateLimit;
use crate::common::exception::{Error, global};
use crate::protection::Protection;
use crate::protection::key::capture;

/// 对应 `RateLimiterAspect#beforePointCut`：解析 Key，取 1 次限流，取不到报 429（`message` 为空白时用默认文案），
/// 取到才执行 handler。
pub(super) async fn around(limit: &RateLimit, request: Request, next: Next) -> Response {
    let Some(protection) = request.extensions().get::<Protection>().cloned() else {
        tracing::error!("路由声明了限流，但没有注入 Protection");
        return Error::internal("未注入 Protection，无法限流").into_response();
    };
    let (request, context) = match capture(request).await {
        Ok(captured) => captured,
        Err(error) => return error.into_response(),
    };
    let key = limit.key_resolver.resolve(&context);

    match protection
        .0
        .try_acquire(&key, limit.count, limit.time, limit.time_unit)
        .await
    {
        Ok(true) => next.run(request).await,
        Ok(false) => {
            tracing::info!(
                method = context.method(),
                path = context.path(),
                "[beforePointCut][请求过于频繁]"
            );
            let message = if limit.message.trim().is_empty() {
                global::TOO_MANY_REQUESTS.msg.to_owned()
            } else {
                limit.message.clone()
            };
            Error::of(global::TOO_MANY_REQUESTS.code, message).into_response()
        }
        Err(error) => error.into_response(),
    }
}
