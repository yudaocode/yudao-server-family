//! 代码生成，对应 Java `CodegenController`、`CodegenServiceImpl`、`CodegenBuilder`、`CodegenEngine`、
//! `DatabaseTableServiceImpl`。

mod builder;
mod engine;
mod handler;
mod meta;
mod model;
mod naming;
mod rust;
mod service;
mod velocity;

#[cfg(test)]
mod golden_tests;

pub use engine::{CodegenBackend, CodegenSettings};
pub(crate) use handler::admin_router;
