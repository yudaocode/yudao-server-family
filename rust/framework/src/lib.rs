//! 芋道 Rust 实现的跨业务能力。
//!
//! 只放与业务表无关的通用能力；业务表、DTO 与流程留在各业务 crate。

// RocketMQ 客户端的类型嵌套很深，检查 `Send`/`Sync` 时超过默认递归上限（其示例同样调高）
#![cfg_attr(feature = "mq-rocketmq", recursion_limit = "512")]

pub mod apilog;
pub mod captcha;
pub mod common;
pub mod config;
mod connection;
pub mod crypto;
pub mod datascope;
pub mod db;
pub mod dict;
pub mod excel;
pub mod ip;
pub mod job;
mod mq;
pub mod operatelog;
pub mod redis;
pub mod security;
pub mod sse;
pub mod tenant;
pub mod web;
pub mod websocket;

pub use common::exception::{Error, ErrorCode, Result};
