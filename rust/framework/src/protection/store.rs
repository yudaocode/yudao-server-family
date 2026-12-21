//! 限流与幂等的存储抽象。Java 里是 `RateLimiterRedisDAO`、`IdempotentRedisDAO` 两个 Redis DAO；Rust 用一个
//! trait 隔开存储，生产实现是 [`RedisConnection`]，单元测试用内存替身（Redis 实现另有真实 Redis 的测试）。

use std::sync::Arc;

use super::time_unit::TimeUnit;
use super::{idempotent, ratelimiter};
use crate::common::exception::Result;
use crate::redis::RedisConnection;
use crate::security::BoxFuture;

/// 限流、幂等的存储。`key` 都是 Key 解析器的结果，Redis 前缀（`rate_limiter:`、`idempotent:`）由实现添加，
/// 与 Java DAO 的 `formatKey` 一致。
pub trait ProtectionStore: Send + Sync + 'static {
    /// 对应 `RateLimiterRedisDAO#tryAcquire`：每 `time` 个 `unit` 内最多放行 `count` 次，取到一次返回 `true`。
    fn try_acquire<'a>(
        &'a self,
        key: &'a str,
        count: u32,
        time: u32,
        unit: TimeUnit,
    ) -> BoxFuture<'a, Result<bool>>;

    /// 对应 `IdempotentRedisDAO#setIfAbsent`：键不存在时写入并设置 `timeout` 个 `unit` 的有效期，返回是否写入。
    fn set_if_absent<'a>(
        &'a self,
        key: &'a str,
        timeout: u32,
        unit: TimeUnit,
    ) -> BoxFuture<'a, Result<bool>>;

    /// 对应 `IdempotentRedisDAO#delete`。
    fn delete<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<()>>;
}

/// 限流与幂等的存储句柄。由 server 以 `Extension` 注入到路由上（与 `Security` 的做法相同）：
///
/// ```ignore
/// router.layer(Extension(Protection::redis(redis_connection)))
/// ```
///
/// 路由声明了 [`rate_limit`](super::rate_limit) 或 [`idempotent`](super::idempotent) 却没有注入时，请求按
/// 系统异常（500）失败并记错误日志，不会悄悄放行。
#[derive(Clone)]
pub struct Protection(pub(super) Arc<dyn ProtectionStore>);

impl Protection {
    pub fn new(store: impl ProtectionStore) -> Self {
        Self(Arc::new(store))
    }

    /// 用 Redis 作存储，键格式与 Java 一致。
    pub fn redis(connection: RedisConnection) -> Self {
        Self::new(connection)
    }
}

impl ProtectionStore for RedisConnection {
    fn try_acquire<'a>(
        &'a self,
        key: &'a str,
        count: u32,
        time: u32,
        unit: TimeUnit,
    ) -> BoxFuture<'a, Result<bool>> {
        Box::pin(async move {
            let mut redis = self.clone();
            ratelimiter::dao::try_acquire(&mut redis, key, count, time, unit).await
        })
    }

    fn set_if_absent<'a>(
        &'a self,
        key: &'a str,
        timeout: u32,
        unit: TimeUnit,
    ) -> BoxFuture<'a, Result<bool>> {
        Box::pin(async move {
            let mut redis = self.clone();
            idempotent::dao::set_if_absent(&mut redis, key, timeout, unit).await
        })
    }

    fn delete<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<()>> {
        Box::pin(async move {
            let mut redis = self.clone();
            idempotent::dao::delete(&mut redis, key).await
        })
    }
}
