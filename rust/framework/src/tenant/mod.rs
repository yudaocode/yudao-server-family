//! 租户作用域，对应 Java `TenantContextHolder` + `TenantDatabaseInterceptor`。
//!
//! 访问带 `tenant_id` 的表时，repo 函数接收 [`TenantCtx`]，查询条件经 [`TenantCtx::condition`] 构造，
//! 插入经 [`TenantCtx::insert_id`] 取租户编号。忽略租户只能显式写 `TenantCtx::Ignore(原因)`。

mod context;

pub use context::TenantCtx;
