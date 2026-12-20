//! 数据库通用辅助：连接、启动时的只读表结构检查、逻辑删除条件、单条查询，以及字段加解密（`encrypt`）。
//!
//! 业务 SQL 留在各功能的 repo 里，这里不出现业务表名。

mod dialect;
pub mod encrypt;
mod insert;
mod schema;
mod soft_delete;

pub use dialect::{find_in_set, signed_id_select};
pub use insert::{insert, insert_get_id, insert_many, insert_with_sequence, request_id};
pub use schema::{
    AFTER_IMPORT_SCRIPT, SchemaCheckError, SequenceTables, TableColumns, check_columns,
    check_sequences,
};
pub use soft_delete::{mark_deleted, mark_deleted_bool, not_deleted, not_deleted_bool};

use chrono::NaiveDateTime;
use sea_orm::{
    ConnectOptions, ConnectionTrait, Database, DatabaseConnection, DbBackend, DbErr, EntityTrait,
    QuerySelect, Select, Statement,
};

use crate::common::exception::{Error, Result};

/// 建立连接池。连接串形如 `mysql://user:password@host:3306/database` 或
/// `postgres://user:password@host:5432/database`。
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

/// 对应 Java `SqlDialectUtils#deleteBatchByLessThan` 配合各 `cleanXxx` 的循环：
/// 按批物理删除 `column < before` 的行（不看逻辑删除与租户），直到某批不足 `limit` 条，返回删除总数。
/// `table`、`column` 只能是代码里写死的标识符。
pub async fn delete_batch_by_less_than<C: ConnectionTrait>(
    db: &C,
    table: &'static str,
    column: &'static str,
    before: NaiveDateTime,
    limit: u64,
) -> Result<u64> {
    let backend = db.get_database_backend();
    let sql = match backend {
        DbBackend::Postgres => format!(
            "DELETE FROM {table} WHERE id IN (SELECT id FROM {table} WHERE {column} < $1 LIMIT $2)"
        ),
        _ => format!("DELETE FROM {table} WHERE {column} < ? LIMIT ?"),
    };
    let mut count = 0;
    for _ in 0..i16::MAX {
        let statement = Statement::from_sql_and_values(
            backend,
            sql.as_str(),
            [before.into(), (limit as i64).into()],
        );
        let deleted = db.execute_raw(statement).await?.rows_affected();
        count += deleted;
        if deleted < limit {
            break;
        }
    }
    Ok(count)
}
