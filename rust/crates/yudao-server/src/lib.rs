//! 服务组装：读取配置、连接数据库、检查表结构、合并各模块路由。

pub mod config;

use axum::Router;
use sea_orm::DatabaseConnection;
use tower_http::trace::TraceLayer;
use yudao_framework::db::{SchemaCheckError, check_columns};

/// 管理端接口前缀，对应 Java `yudao.web.admin-api.prefix`。
const ADMIN_API_PREFIX: &str = "/admin-api";

/// 组装 HTTP 路由。
pub fn app(db: DatabaseConnection) -> Router {
    Router::new()
        .nest(ADMIN_API_PREFIX, yudao_module_system::admin_router(db))
        .layer(TraceLayer::new_for_http())
}

/// 启动时只读检查各模块所需的表和列。
pub async fn check_schema(db: &DatabaseConnection) -> Result<(), SchemaCheckError> {
    check_columns(db, &yudao_module_system::required_tables()).await
}
