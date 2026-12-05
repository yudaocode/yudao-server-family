//! 数据库通用辅助：连接、启动时的只读表结构检查、逻辑删除条件、单条查询。
//!
//! 业务 SQL 留在各功能的 repo 里，这里不出现业务表名。

mod dialect;
mod schema;
mod soft_delete;

pub use dialect::find_in_set;
pub use schema::{SchemaCheckError, TableColumns, check_columns};
pub use soft_delete::{mark_deleted, not_deleted};

use sea_orm::{
    ConnectOptions, ConnectionTrait, Database, DatabaseConnection, DbErr, EntityTrait, QuerySelect,
    Select,
};

use crate::error::{Error, Result};

/// 建立连接池。连接串形如 `mysql://user:password@host:3306/database`。
pub async fn connect(url: &str) -> Result<DatabaseConnection, DbErr> {
    let mut options = ConnectOptions::new(url);
    options.sqlx_logging(false);
    Database::connect(options).await
}

/// 对应 MyBatis-Plus `BaseMapper#selectOne`：没有记录返回 `None`；
/// 多于一条时 Java 抛 `TooManyResultsException`，这里返回系统异常。
pub async fn select_one<E, C>(select: Select<E>, db: &C) -> Result<Option<E::Model>>
where
    E: EntityTrait,
    C: ConnectionTrait,
{
    let mut models = select.limit(2).all(db).await?;
    if models.len() > 1 {
        return Err(Error::internal(format!(
            "Expected one result (or null) to be returned by selectOne() on {}, but found more",
            E::default().table_name()
        )));
    }
    Ok(models.pop())
}
