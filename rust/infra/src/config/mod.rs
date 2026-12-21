//! 参数配置，对应 Java `ConfigController`、`ConfigServiceImpl`、`ConfigMapper`。

mod dto;
pub(crate) mod handler;
mod repo;
mod service;

pub(crate) use handler::admin_router;
pub(crate) use service::get_config_value_for_api;
