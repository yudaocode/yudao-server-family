//! 租户，对应 Java `TenantController`、`TenantService`、`TenantMapper`。

mod dto;
mod handler;
pub(crate) mod repo;
pub(crate) mod service;

pub(crate) use handler::admin_router;
pub(crate) use service::TenantService;
