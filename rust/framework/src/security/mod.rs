//! 认证、租户与权限守卫，对应 Java `TokenAuthenticationFilter`、Spring Security 的 permitAll 规则、
//! `TenantContextWebFilter`、`TenantSecurityWebFilter` 和 `@PreAuthorize("@ss.hasPermission(...)")`。
//!
//! 处理顺序与 Java 过滤器顺序一致：
//! 1. [`authenticate`]（全局）：解析 `tenant-id` 请求头和访问令牌，令牌无效时按匿名处理；
//! 2. [`Access`] 的登录要求：受保护路由未登录返回 401；
//! 3. [`Access`] 的租户校验：越权访问其它租户返回 403，未传租户返回 400，租户无效按业务错误返回；
//! 4. [`permission`] 包装的 handler：先提取并校验参数（400），全部取到后缺少权限返回 403，与 Spring MVC
//!    先绑定参数、再由 `@PreAuthorize` 判权限的顺序一致；按条件判不同权限码时在 handler 里用 [`Authorize`]。
//!
//! 令牌校验、权限判定、租户校验由 system 实现 [`SecurityBackend`]，server 注入。
//!
//! 文件：`context`（请求头常量、登录用户、租户上下文、调用方）、`backend`（业务模块实现的后端）、
//! `authenticate`（全局认证层与兜底路由）、`access`（路由访问规则与权限码）。

mod access;
mod authenticate;
mod backend;
mod context;

pub use access::{Access, Authorize, Guarded, any_permission, permission};
pub use authenticate::{
    RequestToken, authenticate, authenticate_layer, bearer_token, fallback, method_not_allowed,
};
pub use backend::{BoxFuture, Security, SecurityBackend};
pub(crate) use context::RequestPath;
pub use context::{
    Caller, LoginUser, TENANT_ID_HEADER, TOKEN_HEADER, TOKEN_PARAMETER, TenantContext,
    VISIT_TENANT_ID_HEADER,
};
