//! 租户，对应 Java `TenantController`、`TenantService`、`TenantMapper`。

mod handler;
mod repo;
mod service;

pub(crate) use handler::admin_router;
