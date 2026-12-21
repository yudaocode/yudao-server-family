//! 限流，对应 Java `yudao-spring-boot-starter-protection` 的 `ratelimiter` 包：`@RateLimiter`、
//! `RateLimiterAspect`、五个 Key 解析器与 `RateLimiterRedisDAO`。
//!
//! 文件：`annotation`（[`RateLimit`]、[`rate_limit`]）、`aspect`（路由层）、`dao`（Redis，移植自 Redisson）。

mod annotation;
mod aspect;
pub(super) mod dao;

pub use annotation::{RateLimit, rate_limit};
