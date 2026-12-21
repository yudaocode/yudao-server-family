use std::sync::Arc;

use axum::extract::Request;
use axum::middleware::{Next, from_fn};
use axum::routing::MethodRouter;

use super::aspect;
use crate::protection::key::KeyResolver;
use crate::protection::time_unit::TimeUnit;

/// 幂等设置，对应 Java `@Idempotent`；默认值与 Java 一致（超时 1 秒、全局级别、异常时删除 Key、提示
/// 「重复请求，请稍后重试」）。
///
/// ```ignore
/// // @Idempotent(timeout = 10, message = "正在提交中", keyResolver = UserIdempotentKeyResolver.class)
/// .route("/create", idempotent(
///     post(create_order),
///     Idempotent::new().timeout(10, TimeUnit::Seconds).message("正在提交中").key_resolver(KeyResolver::User),
/// ))
/// ```
#[derive(Debug, Clone)]
pub struct Idempotent {
    pub(in crate::protection) timeout: u32,
    pub(in crate::protection) time_unit: TimeUnit,
    pub(in crate::protection) message: String,
    pub(in crate::protection) key_resolver: KeyResolver,
    pub(in crate::protection) delete_key_when_exception: bool,
}

impl Default for Idempotent {
    fn default() -> Self {
        Self {
            timeout: 1,
            time_unit: TimeUnit::Seconds,
            message: "重复请求，请稍后重试".to_owned(),
            key_resolver: KeyResolver::Default,
            delete_key_when_exception: true,
        }
    }
}

impl Idempotent {
    pub fn new() -> Self {
        Self::default()
    }

    /// 幂等的超时时间与单位，对应 `timeout`、`timeUnit`；默认 1 秒。执行时间超过它时，请求还是会进来。
    #[must_use]
    pub fn timeout(mut self, timeout: u32, unit: TimeUnit) -> Self {
        self.timeout = timeout;
        self.time_unit = unit;
        self
    }

    /// 正在执行中的提示，对应 `message`；与 Java 一样原样使用（空串就是空文案）。
    #[must_use]
    pub fn message(mut self, message: impl Into<String>) -> Self {
        self.message = message.into();
        self
    }

    /// Key 解析器，对应 `keyResolver`（与 `keyArg`，见 [`KeyResolver::expression`]）；默认全局级别。
    #[must_use]
    pub fn key_resolver(mut self, key_resolver: KeyResolver) -> Self {
        self.key_resolver = key_resolver;
        self
    }

    /// 发生异常时是否删除 Key，对应 `deleteKeyWhenException`；默认 `true`。
    ///
    /// Rust 的 handler 以返回值报告失败，没有异常：响应带非 0 的统一结果 `code`（业务错误与系统异常都
    /// 经 `Error` 转成这样的响应），或没有统一结果但 HTTP 状态是 4xx、5xx，都按「发生异常」处理。
    #[must_use]
    pub fn delete_key_when_exception(mut self, delete: bool) -> Self {
        self.delete_key_when_exception = delete;
        self
    }

    /// 给路由加上幂等，同 [`idempotent`]。
    pub fn apply<S: Clone + Send + Sync + 'static>(
        self,
        route: MethodRouter<S>,
    ) -> MethodRouter<S> {
        let config = Arc::new(self);
        route.layer(from_fn(move |request: Request, next: Next| {
            let config = Arc::clone(&config);
            async move { aspect::around(&config, request, next).await }
        }))
    }
}

/// 给路由加上幂等，对应在 Controller 方法上标 `@Idempotent`：窗口内的重复请求不再进入 handler，响应业务码 900。
///
/// 需要 server 注入 [`Protection`](crate::protection::Protection)。
pub fn idempotent<S: Clone + Send + Sync + 'static>(
    route: MethodRouter<S>,
    config: Idempotent,
) -> MethodRouter<S> {
    config.apply(route)
}
