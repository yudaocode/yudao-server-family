//! 数据源配置，对应 Java `DataSourceConfigController`、`DataSourceConfigServiceImpl`。
//!
//! `infra_data_source_config` 忽略租户（`DataSourceConfigDO` 标注 `@TenantIgnore`）。密码按 Java
//! `EncryptTypeHandler` 用 AES 加密后存储，响应不含密码。编号 0 是本服务连接的主库（Java 取
//! `spring.datasource.dynamic` 的 primary），不落库。
//!
//! 保存前的连接校验：Java 用 JDBC `DriverManager` 尝试连接；这里只编入了 MySQL 与 PostgreSQL 驱动，
//! 只能校验 `jdbc:mysql://`、`jdbc:postgresql://` 地址，其它数据库的地址一律视为无法连接（1_001_007_001）。
//!
//! 文件：`handler`（接口）、`dto`（请求与响应 VO）、`service`（设置与增删改）、`repo`（查询）、
//! `jdbc`（主库展示、JDBC 地址转换与连接校验）。

mod dto;
mod handler;
mod jdbc;
mod repo;
mod service;

use axum::Router;
use axum::routing::{delete, get, post, put};
use yudao_framework::security::{Access, permission};

use crate::InfraCtx;
pub(crate) use jdbc::{CONNECT_TIMEOUT, ID_MASTER, jdbc_to_driver_url};
pub(crate) use service::DataSourceSettings;

pub(crate) fn admin_router() -> Router<InfraCtx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/infra/data-source-config/create",
                permission(post(handler::create), "infra:data-source-config:create"),
            )
            .route(
                "/infra/data-source-config/update",
                permission(put(handler::update), "infra:data-source-config:update"),
            )
            .route(
                "/infra/data-source-config/delete",
                permission(
                    delete(handler::delete_one),
                    "infra:data-source-config:delete",
                ),
            )
            .route(
                "/infra/data-source-config/delete-list",
                permission(
                    delete(handler::delete_list),
                    "infra:data-source-config:delete",
                ),
            )
            .route(
                "/infra/data-source-config/get",
                permission(get(handler::get_one), "infra:data-source-config:query"),
            )
            .route(
                "/infra/data-source-config/list",
                permission(get(handler::list), "infra:data-source-config:query"),
            ),
    )
}
