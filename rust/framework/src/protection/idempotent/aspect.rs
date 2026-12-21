//! 拦截声明了幂等的路由，对应 Java `IdempotentAspect`。

use axum::extract::Request;
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};

use super::Idempotent;
use crate::apilog::ResultMeta;
use crate::common::exception::{Error, global};
use crate::protection::Protection;
use crate::protection::key::capture;

/// 对应 `IdempotentAspect#aroundPointCut`：1. 锁定 Key，失败报 900；2. 执行 handler；3. 失败时按
/// `deleteKeyWhenException` 删除 Key。
pub(super) async fn around(config: &Idempotent, request: Request, next: Next) -> Response {
    let Some(protection) = request.extensions().get::<Protection>().cloned() else {
        tracing::error!("路由声明了幂等，但没有注入 Protection");
        return Error::internal("未注入 Protection，无法做幂等").into_response();
    };
    let (request, context) = match capture(request).await {
        Ok(captured) => captured,
        Err(error) => return error.into_response(),
    };
    let key = config.key_resolver.resolve(&context);

    // 1. 锁定 Key；锁定失败，报重复请求
    match protection
        .0
        .set_if_absent(&key, config.timeout, config.time_unit)
        .await
    {
        Ok(true) => {}
        Ok(false) => {
            tracing::info!(
                method = context.method(),
                path = context.path(),
                "[aroundPointCut][存在重复请求]"
            );
            return Error::of(global::REPEATED_REQUESTS.code, config.message.clone())
                .into_response();
        }
        Err(error) => return error.into_response(),
    }

    // 2. 执行逻辑
    let response = next.run(request).await;

    // 3. 异常时，删除 Key，避免下次请求无法正常执行
    // 参考美团 GTIS 思路：https://tech.meituan.com/2016/09/29/distributed-system-mutually-exclusive-idempotence-cerberus-gtis.html
    if config.delete_key_when_exception
        && failed(&response)
        && let Err(error) = protection.0.delete(&key).await
    {
        tracing::warn!(%error, "[aroundPointCut][删除幂等 Key 失败，等待其自然过期]");
    }
    response
}

/// handler 是否「抛出了异常」：统一结果的 `code` 非 0；没有统一结果（下载等）时看 HTTP 状态。
fn failed(response: &Response) -> bool {
    match response.extensions().get::<ResultMeta>() {
        Some(meta) => meta.code != global::SUCCESS.code,
        None => response.status().is_client_error() || response.status().is_server_error(),
    }
}
