//! 芋道 System（系统管理）模块。
//!
//! # 忽略租户的表
//!
//! 对应 Java 标注 `@TenantIgnore` 的实体，查询不加租户条件：
//!
//! - `system_tenant`：Java `TenantDO` 标注 `@TenantIgnore`，表本身没有 `tenant_id` 列。

mod entity;
mod tenant;

use axum::Router;
use sea_orm::DatabaseConnection;
use yudao_framework::db::TableColumns;

/// 管理端路由，由 server 挂到 `/admin-api` 下。
pub fn admin_router(db: DatabaseConnection) -> Router {
    tenant::admin_router(db)
}

/// 本模块读写的表和列，供 server 启动时只读检查。
pub fn required_tables() -> Vec<TableColumns> {
    vec![TableColumns::of(entity::tenant::Entity).with_soft_delete()]
}
