//! 菜单，对应 Java `MenuController`、`MenuServiceImpl`、`MenuMapper`。

mod dto;
pub(crate) mod handler;
mod repo;
mod service;

pub(crate) use handler::admin_router;
