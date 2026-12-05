//! 芋道 Rust 实现的跨业务能力。
//!
//! 只放与业务表无关的通用能力；业务表、DTO 与流程留在各业务 crate。

pub mod apilog;
pub mod captcha;
pub mod crypto;
pub mod datascope;
pub mod db;
pub mod dict;
pub mod error;
pub mod excel;
pub mod ip;
pub mod job;
pub mod json;
pub mod operatelog;
pub mod push;
pub mod redis;
pub mod security;
pub mod tenant;
pub mod time;
pub mod validation;
pub mod web;

pub use error::{Error, ErrorCode, Result};
