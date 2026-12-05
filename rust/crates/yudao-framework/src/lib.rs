//! 芋道 Rust 实现的跨业务能力。
//!
//! 只放与业务表无关的通用能力；业务表、DTO 与流程留在各业务 crate。

pub mod datascope;
pub mod db;
pub mod error;
pub mod ip;
pub mod json;
pub mod time;
pub mod web;

pub use error::{Error, ErrorCode, Result};
