//! 通用查询：单条查询与按时间分批删除。

use chrono::NaiveDateTime;
use sea_orm::{ConnectionTrait, DbBackend, EntityTrait, QuerySelect, Select, Statement};

use crate::common::exception::{Error, Result};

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
