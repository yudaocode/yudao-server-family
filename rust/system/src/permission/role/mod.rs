//! 角色，对应 Java `RoleController`、`RoleServiceImpl`、`RoleMapper`。

mod dto;
mod handler;
pub(crate) mod repo;
pub(crate) mod service;

pub(crate) use dto::RoleSaveReqVo;
pub(crate) use handler::admin_router;
