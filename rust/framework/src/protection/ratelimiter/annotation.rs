use std::sync::Arc;

use axum::extract::Request;
use axum::middleware::{Next, from_fn};
use axum::routing::MethodRouter;

use super::aspect;
use crate::protection::key::KeyResolver;
use crate::protection::time_unit::TimeUnit;

/// 限流设置，对应 Java `@RateLimiter`；默认值与 Java 一致（1 秒内最多 100 次、全局级别、提示用 429 的默认文案）。
///
/// ```ignore
/// // @RateLimiter(time = 10, timeUnit = TimeUnit.SECONDS, count = 3, keyResolver = ClientIpRateLimiterKeyResolver.class)
/// .route("/send-sms-code", rate_limit(
///     post(send_sms_code),
///     RateLimit::new().time(10, TimeUnit::Seconds).count(3).key_resolver(KeyResolver::ClientIp),
/// ))
/// ```
#[derive(Debug, Clone)]
pub struct RateLimit {
    pub(in crate::protection) time: u32,
    pub(in crate::protection) time_unit: TimeUnit,
    pub(in crate::protection) count: u32,
    pub(in crate::protection) message: String,
    pub(in crate::protection) key_resolver: KeyResolver,
}

impl Default for RateLimit {
    fn default() -> Self {
        Self {
            time: 1,
            time_unit: TimeUnit::Seconds,
            count: 100,
            message: String::new(),
            key_resolver: KeyResolver::Default,
        }
    }
}

impl RateLimit {
    pub fn new() -> Self {
        Self::default()
    }

    /// 限流的时间与单位，对应 `time`、`timeUnit`；默认 1 秒。窗口先按 `TimeUnit#toSeconds` 截断到秒。
    #[must_use]
    pub fn time(mut self, time: u32, unit: TimeUnit) -> Self {
        self.time = time;
        self.time_unit = unit;
        self
    }

    /// 窗口内允许的次数，对应 `count`；默认 100。
    #[must_use]
    pub fn count(mut self, count: u32) -> Self {
        self.count = count;
        self
    }

    /// 被限流时的提示，对应 `message`；留空（或全空白）时用 429 的默认文案「请求过于频繁，请稍后重试」。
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

    /// 给路由加上限流，同 [`rate_limit`]。
    pub fn apply<S: Clone + Send + Sync + 'static>(
        self,
        route: MethodRouter<S>,
    ) -> MethodRouter<S> {
        let limit = Arc::new(self);
        route.layer(from_fn(move |request: Request, next: Next| {
            let limit = Arc::clone(&limit);
            async move { aspect::around(&limit, request, next).await }
        }))
    }
}

/// 给路由加上限流，对应在 Controller 方法上标 `@RateLimiter`：被限流的请求不再进入 handler，响应业务码 429。
///
/// 需要 server 注入 [`Protection`](crate::protection::Protection)，登录用户、客户端 IP 等由全局的认证层提供。
pub fn rate_limit<S: Clone + Send + Sync + 'static>(
    route: MethodRouter<S>,
    limit: RateLimit,
) -> MethodRouter<S> {
    limit.apply(route)
}
