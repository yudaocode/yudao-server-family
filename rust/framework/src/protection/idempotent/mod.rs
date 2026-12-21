//! 幂等，对应 Java `yudao-spring-boot-starter-protection` 的 `idempotent` 包：`@Idempotent`、
//! `IdempotentAspect`、三个 Key 解析器与 `IdempotentRedisDAO`。
//!
//! 文件：`annotation`（[`Idempotent`]、[`idempotent`]）、`aspect`（路由层）、`dao`（Redis）。

mod annotation;
mod aspect;
pub(super) mod dao;

pub use annotation::{Idempotent, idempotent};
