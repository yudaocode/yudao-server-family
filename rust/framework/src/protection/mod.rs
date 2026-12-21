//! 限流与幂等，对应 Java `yudao-spring-boot-starter-protection` 的 `ratelimiter`、`idempotent`。
//!
//! Java 在 Controller 方法上标 `@RateLimiter`、`@Idempotent`，由 AOP 切面拦截；Rust 在路由上包装：
//!
//! ```ignore
//! use yudao_framework::protection::{Idempotent, KeyResolver, RateLimit, TimeUnit, idempotent, rate_limit};
//!
//! Router::new()
//!     // @RateLimiter(time = 10, timeUnit = SECONDS, count = 3, keyResolver = ClientIpRateLimiterKeyResolver.class)
//!     .route("/send", rate_limit(
//!         post(send),
//!         RateLimit::new().time(10, TimeUnit::Seconds).count(3).key_resolver(KeyResolver::ClientIp),
//!     ))
//!     // @Idempotent(timeout = 5, message = "正在提交中", keyResolver = UserIdempotentKeyResolver.class)
//!     .route("/create", idempotent(
//!         post(create),
//!         Idempotent::new().timeout(5, TimeUnit::Seconds).message("正在提交中").key_resolver(KeyResolver::User),
//!     ))
//!     // server 注入存储
//!     .layer(Extension(Protection::redis(redis_connection)))
//! ```
//!
//! 错误与 Java 一致，经 [`crate::Error`] 返回统一结果：限流 `429`「请求过于频繁，请稍后重试」
//! （`TOO_MANY_REQUESTS`），幂等 `900`「重复请求，请稍后重试」（`REPEATED_REQUESTS`），文案可由 `message` 覆盖；
//! Redis 故障是系统异常 `500`。
//!
//! 范围：Java 的 `protection` starter 还有 `lock4j`、`signature`、`desensitize`、`encrypt`、`xss`。Java 基线
//! 的 System、Infra 接口都没有用到它们，按「按需实现，不预建空实现」暂不移植；`@RateLimiter`、`@Idempotent`
//! 在基线里同样没有业务接口使用（`AuthController` 的 `@RateLimiter` 是注释掉的），本模块只提供框架能力。
//!
//! 文件：`ratelimiter`、`idempotent`（各含配置、路由层、Redis）、`key`（Key 解析器）、`store`（存储抽象与
//! 注入句柄）、`time_unit`、`digest`。

mod digest;
pub mod idempotent;
mod key;
pub mod ratelimiter;
mod store;
mod time_unit;

#[cfg(test)]
mod tests;

pub use idempotent::{Idempotent, idempotent};
pub use key::{KeyContext, KeyResolver};
pub use ratelimiter::{RateLimit, rate_limit};
pub use store::{Protection, ProtectionStore};
pub use time_unit::TimeUnit;
