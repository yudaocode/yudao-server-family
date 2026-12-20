//! 生成用的元数据：`database`（读取数据库表结构，对应 Java `DatabaseTableServiceImpl`）、`model`（模板里的表、
//! 字段对象与 `CodegenHelper`）、`naming`（hutool 字符串工具）。

pub(super) mod database;
pub(super) mod model;
pub(super) mod naming;
