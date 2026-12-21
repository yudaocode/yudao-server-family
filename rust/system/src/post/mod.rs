//! 岗位，对应 Java `PostController`、`PostServiceImpl`、`PostMapper`。

mod dto;
pub(crate) mod handler;
mod repo;
pub(crate) mod service;

pub(crate) use handler::admin_router;
