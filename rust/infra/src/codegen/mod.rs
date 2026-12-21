//! 代码生成，对应 Java `CodegenController`、`CodegenServiceImpl`、`CodegenBuilder`、`CodegenEngine`、
//! `DatabaseTableServiceImpl`。
//!
//! 目录：`engine/`（生成引擎、Rust 原生生成与 Velocity 模板子集）、`meta/`（数据库表结构、模板数据对象与命名
//! 工具）；`builder`、`handler`、`service` 与 golden 单测留在本层。模板文件在 `infra/resources/codegen/`。

mod builder;
mod engine;
pub(crate) mod handler;
mod meta;
mod service;

#[cfg(test)]
mod golden_tests;

pub use engine::generator::{CodegenBackend, CodegenSettings};
pub(crate) use handler::admin_router;
