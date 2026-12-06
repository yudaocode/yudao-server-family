//! 部门，对应 Java `DeptController`、`DeptServiceImpl`、`DeptMapper`。

mod dto;
mod handler;
pub(crate) mod repo;
pub(crate) mod service;

pub(crate) use handler::admin_router;
