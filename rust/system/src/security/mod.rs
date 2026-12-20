//! 框架认证、权限、租户校验的 System 实现（`backend`），对应 Java `OAuth2TokenApi`、`PermissionApi`、
//! `TenantFrameworkService`。

mod backend;

pub(crate) use backend::SystemSecurity;
