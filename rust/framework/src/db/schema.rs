use std::collections::BTreeSet;

use sea_orm::{
    ConnectionTrait, DbBackend, DbErr, EntityTrait, IdenStatic, Iterable, Statement, Value,
};

use super::soft_delete::DELETED_COLUMN;

/// 一张表及本服务读写到的列。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TableColumns {
    pub table: String,
    pub columns: Vec<String>,
}

impl TableColumns {
    /// entity 映射的表和全部列。
    pub fn of<E: EntityTrait>(entity: E) -> Self {
        Self {
            table: entity.table_name().to_owned(),
            columns: E::Column::iter()
                .map(|column| column.as_str().to_owned())
                .collect(),
        }
    }

    /// 再加上逻辑删除列，用于通过 [`super::not_deleted`] 查询的表。
    pub fn with_soft_delete(mut self) -> Self {
        self.columns.push(DELETED_COLUMN.to_owned());
        self
    }
}

#[derive(Debug, thiserror::Error)]
pub enum SchemaCheckError {
    #[error("数据库缺少所需的表或列：{}", .0.join(", "))]
    Missing(Vec<String>),
    #[error("暂不支持的数据库：{0:?}")]
    UnsupportedBackend(DbBackend),
    #[error(transparent)]
    Db(#[from] DbErr),
}

/// 启动时只读检查所需的表和列，缺失时返回全部缺失项。不建表，也不改表。
///
/// 在 `information_schema.COLUMNS` 里查找：MySQL 取当前库（`DATABASE()`），PostgreSQL 取当前
/// schema（`current_schema()`，默认 `public`）。
pub async fn check_columns<C: ConnectionTrait>(
    db: &C,
    required: &[TableColumns],
) -> Result<(), SchemaCheckError> {
    let backend = db.get_database_backend();
    if required.is_empty() {
        return Ok(());
    }

    let sql = match backend {
        DbBackend::MySql => format!(
            "SELECT TABLE_NAME AS table_name, COLUMN_NAME AS column_name \
             FROM information_schema.COLUMNS \
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME IN ({})",
            vec!["?"; required.len()].join(", ")
        ),
        // `sql_identifier` 是域类型，转成 text 再读
        DbBackend::Postgres => format!(
            "SELECT table_name::text AS table_name, column_name::text AS column_name \
             FROM information_schema.columns \
             WHERE table_schema = current_schema() AND table_name IN ({})",
            (1..=required.len())
                .map(|index| format!("${index}"))
                .collect::<Vec<_>>()
                .join(", ")
        ),
        other => return Err(SchemaCheckError::UnsupportedBackend(other)),
    };
    let values = required
        .iter()
        .map(|table| Value::from(table.table.as_str()));
    let rows = db
        .query_all_raw(Statement::from_sql_and_values(backend, sql, values))
        .await?;
    let mut existing = BTreeSet::new();
    for row in rows {
        let table: String = row.try_get("", "table_name")?;
        let column: String = row.try_get("", "column_name")?;
        existing.insert((table, column));
    }

    let missing = missing_columns(required, &existing);
    if missing.is_empty() {
        Ok(())
    } else {
        Err(SchemaCheckError::Missing(missing))
    }
}

fn missing_columns(
    required: &[TableColumns],
    existing: &BTreeSet<(String, String)>,
) -> Vec<String> {
    required
        .iter()
        .flat_map(|table| {
            table.columns.iter().filter_map(move |column| {
                let key = (table.table.clone(), column.clone());
                (!existing.contains(&key)).then(|| format!("{}.{}", table.table, column))
            })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeSet;

    use super::{TableColumns, missing_columns};

    #[test]
    fn lists_every_missing_column() {
        let table = |table: &str, columns: &[&str]| TableColumns {
            table: table.to_owned(),
            columns: columns.iter().map(|column| (*column).to_owned()).collect(),
        };
        let required = [
            table("system_tenant", &["id", "name", "deleted"]),
            table("system_users", &["id"]),
        ];
        let existing: BTreeSet<_> = [("system_tenant", "id"), ("system_tenant", "name")]
            .into_iter()
            .map(|(table, column)| (table.to_owned(), column.to_owned()))
            .collect();
        assert_eq!(
            missing_columns(&required, &existing),
            ["system_tenant.deleted", "system_users.id"]
        );
    }
}
