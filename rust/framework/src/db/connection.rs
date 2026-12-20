//! 建立数据库连接池。

use sea_orm::{ConnectOptions, Database, DatabaseConnection, DbErr};

use crate::common::exception::Result;

/// 建立连接池。连接串形如 `mysql://user:password@host:3306/database` 或
/// `postgres://user:password@host:5432/database`。
pub async fn connect(url: &str) -> Result<DatabaseConnection, DbErr> {
    let mut options = ConnectOptions::new(url);
    options.sqlx_logging(false);
    Database::connect(options).await
}
