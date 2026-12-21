//! 部门，对应 Java `controller.admin.dept` 下的 `DeptController`、`DeptServiceImpl`、`DeptMapper`；岗位是平级的
//! `post`。

mod dto;
pub(crate) mod handler;
pub(crate) mod repo;
pub(crate) mod service;

pub(crate) use handler::admin_router;
