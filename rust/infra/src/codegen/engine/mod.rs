//! 生成引擎：`generator`（对应 Java `CodegenEngine`）、`rust`（Rust 原生后端的模板数据）、`velocity`（Velocity
//! 模板子集）。

pub(super) mod generator;
pub(super) mod rust;
pub(super) mod velocity;
