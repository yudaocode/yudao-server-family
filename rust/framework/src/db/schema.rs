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
    #[error(
        "主键序列 {sequence} 的下一个值 {next} 不大于 {table} 已用的主键 {used}，新写入会主键冲突；\
         请先执行 SELECT setval('{sequence}', {used}) 再启动（只前移序列，不改数据）"
    )]
    SequenceBehind {
        sequence: String,
        next: i64,
        table: String,
        used: i64,
    },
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

/// 一个主键序列与从它取主键的表（PostgreSQL）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SequenceTables {
    pub sequence: &'static str,
    pub tables: Vec<&'static str>,
}

/// 启动时只读检查 PostgreSQL 主键序列的下一个值大于各表已用的最大主键（含逻辑删除的行），否则新写入
/// 会主键冲突，例如早先按别的序列写入过的表改从共用序列取值。只读，不推进序列；MySQL 用自增列，不检查。
pub async fn check_sequences<C: ConnectionTrait>(
    db: &C,
    required: &[SequenceTables],
) -> Result<(), SchemaCheckError> {
    if db.get_database_backend() != DbBackend::Postgres {
        return Ok(());
    }
    for item in required {
        // 序列名、表名都是代码里的常量，不来自外部输入
        let row = db
            .query_one_raw(Statement::from_string(
                DbBackend::Postgres,
                format!(
                    "SELECT CASE WHEN is_called THEN last_value + 1 ELSE last_value END AS next \
                     FROM \"{}\"",
                    item.sequence
                ),
            ))
            .await?
            .ok_or_else(|| DbErr::RecordNotFound(item.sequence.to_owned()))?;
        let next: i64 = row.try_get("", "next")?;
        let mut used: Option<(&str, i64)> = None;
        for table in &item.tables {
            let row = db
                .query_one_raw(Statement::from_string(
                    DbBackend::Postgres,
                    format!("SELECT CAST(MAX(id) AS BIGINT) AS used FROM \"{table}\""),
                ))
                .await?;
            let max = match row {
                Some(row) => row.try_get::<Option<i64>>("", "used")?,
                None => None,
            };
            if let Some(max) = max
                && used.is_none_or(|(_, current)| max > current)
            {
                used = Some((table, max));
            }
        }
        if let Some((table, used)) = used
            && used >= next
        {
            return Err(SchemaCheckError::SequenceBehind {
                sequence: item.sequence.to_owned(),
                next,
                table: table.to_owned(),
                used,
            });
        }
    }
    Ok(())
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
