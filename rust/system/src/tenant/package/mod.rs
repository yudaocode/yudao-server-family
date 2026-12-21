//! 租户套餐，对应 Java `TenantPackageController`、`TenantPackageServiceImpl`、`TenantPackageMapper`。

mod dto;
pub(crate) mod handler;
pub(crate) mod repo;
pub(crate) mod service;

pub(crate) use handler::admin_router;
