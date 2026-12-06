//! 芋道 Rust 实现的跨业务能力。
//!
//! 只放与业务表无关的通用能力；业务表、DTO 与流程留在各业务 crate。

// RocketMQ 客户端的类型嵌套很深，检查 `Send`/`Sync` 时超过默认递归上限（其示例同样调高）
#![cfg_attr(feature = "mq-rocketmq", recursion_limit = "512")]

pub mod apilog;
pub mod captcha;
mod connection;
pub mod crypto;
pub mod datascope;
pub mod db;
pub mod dict;
pub mod error;
pub mod excel;
pub mod ip;
pub mod job;
mod mq;
pub mod operatelog;
pub mod redis;
pub mod security;
pub mod sse;
pub mod tenant;
pub mod util;
pub mod validation;
pub mod web;
pub mod websocket;

pub use error::{Error, ErrorCode, Result};
// 兼容已发布的 `yudao_framework::json`、`yudao_framework::time` 路径；
// 仓内写 `util::json`、`util::time`。
pub use util::{json, time};
