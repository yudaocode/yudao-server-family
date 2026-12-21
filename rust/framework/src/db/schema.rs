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
        "主键序列 {sequence} 的下一个值 {next} 不大于 {table}.{column} 已用的编号 {used}，新写入会主键冲突；\
         请先停掉所有从该序列取号的程序（本服务各版本、Java 及其它实现）并断开它们的连接，再执行 \
         {script}（按执行时各表的最大编号只前移序列，不会回退当前值，不改数据），然后启动",
        script = AFTER_IMPORT_SCRIPT
    )]
    SequenceBehind {
        sequence: String,
        next: i64,
        table: String,
        column: String,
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

/// PostgreSQL 导入根 SQL 之后、升级到共用令牌序列时由部署方执行的脚本（相对仓库根目录）。
pub const AFTER_IMPORT_SCRIPT: &str = "rust/deploy/postgresql-after-import.sql";

/// 一个序列与取自它的编号列（PostgreSQL）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SequenceTables {
    pub sequence: &'static str,
    /// `(表, 列)`：用该序列取值的主键，或保存这类编号的列（如各表的 `tenant_id`）。
    pub columns: Vec<(&'static str, &'static str)>,
    /// 落后时只记警告、照常启动：Java 用同一份数据也会在写入时如实报错、不会写坏数据的情形。
    pub warn_only: bool,
}

/// 序列的下一个值；读不到确切值时为 `None`。
///
/// 有 `SELECT` 权限时直接读序列的 `last_value`、`is_called`。只授予 `USAGE`（`nextval` 所需的最小权限）
/// 时改读 `pg_sequences` 视图：它的 `last_value` 是最近发出的值，`is_called` 为假（从未取号，或
/// `setval(.., false)`）时为空，此时分不清下一个值，返回 `None`；只有 `UPDATE` 权限时视图也读不到。
/// 序列名按 `search_path` 解析，与 `nextval('名称')` 一致。
async fn next_value<C: ConnectionTrait>(db: &C, sequence: &str) -> Result<Option<i64>, DbErr> {
    // openGauss 5.0 的兼容版本为 9.2，步长仍在序列本身，没有 pg_sequences 视图。
    let info = db
        .query_one_raw(Statement::from_sql_and_values(
            DbBackend::Postgres,
            "SELECT current_setting('server_version_num')::int < 100000 AS legacy, \
             has_sequence_privilege($1::text, 'SELECT') AS selectable",
            [Value::from(sequence)],
        ))
        .await?
        .ok_or_else(|| DbErr::RecordNotFound(sequence.to_owned()))?;
    let legacy = info.try_get::<bool>("", "legacy")?;
    if info.try_get::<bool>("", "selectable")? {
        // 序列名是代码里的常量，不来自外部输入。
        let increment = if legacy {
            "increment_by"
        } else {
            "(SELECT seqincrement FROM pg_sequence WHERE seqrelid = $1::text::regclass)"
        };
        let sql = format!(
            "SELECT last_value, is_called, {increment} AS increment_by FROM \"{sequence}\""
        );
        let row = db
            .query_one_raw(Statement::from_sql_and_values(
                DbBackend::Postgres,
                sql,
                (!legacy).then(|| Value::from(sequence)),
            ))
            .await?
            .ok_or_else(|| DbErr::RecordNotFound(sequence.to_owned()))?;
        let last: i64 = row.try_get("", "last_value")?;
        let called: bool = row.try_get("", "is_called")?;
        let increment: i64 = row.try_get("", "increment_by")?;
        return Ok(Some(if called { last + increment } else { last }));
    }
    if legacy {
        return Ok(None);
    }
    let row = db
        .query_one_raw(Statement::from_sql_and_values(
            DbBackend::Postgres,
            "SELECT s.last_value, s.increment_by \
             FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace \
             JOIN pg_sequences s ON s.schemaname = n.nspname AND s.sequencename = c.relname \
             WHERE c.oid = to_regclass($1)",
            [Value::from(sequence)],
        ))
        .await?
        .ok_or_else(|| DbErr::RecordNotFound(sequence.to_owned()))?;
    let increment: i64 = row.try_get("", "increment_by")?;
    Ok(row
        .try_get::<Option<i64>>("", "last_value")?
        .map(|last| last + increment))
}

/// 启动时只读检查 PostgreSQL 序列的下一个值大于取自它的各列已用的最大编号（含逻辑删除的行），否则新写入
/// 会主键冲突，例如早先按别的序列写入过的表改从共用序列取值。只读，不推进序列；MySQL 用自增列，不检查。
///
/// 先读各列的最大编号、再读序列：序列只前进，已写入的编号在取号时已被序列越过，所以其它实例（新旧版本或
/// Java）在检查期间照常签发也不会误报。各列都为空时不读序列；读不到确切的下一个值时（见 [`next_value`]）
/// 记警告后跳过，不拒绝启动。
pub async fn check_sequences<C: ConnectionTrait>(
    db: &C,
    required: &[SequenceTables],
) -> Result<(), SchemaCheckError> {
    if db.get_database_backend() != DbBackend::Postgres {
        return Ok(());
    }
    for item in required {
        let mut used: Option<(&str, &str, i64)> = None;
        for &(table, column) in &item.columns {
            // 序列名、表名、列名都是代码里的常量，不来自外部输入
            let row = db
                .query_one_raw(Statement::from_string(
                    DbBackend::Postgres,
                    format!("SELECT CAST(MAX(\"{column}\") AS BIGINT) AS used FROM \"{table}\""),
                ))
                .await?;
            let max = match row {
                Some(row) => row.try_get::<Option<i64>>("", "used")?,
                None => None,
            };
            if let Some(max) = max
                && used.is_none_or(|(_, _, current)| max > current)
            {
                used = Some((table, column, max));
            }
        }
        let Some((table, column, used)) = used else {
            continue;
        };
        let Some(next) = next_value(db, item.sequence).await? else {
            tracing::warn!(
                sequence = item.sequence,
                "读不到序列的下一个值（当前账号没有 SELECT 权限且序列未取过号或被 setval(.., false)，\
                 或只有 UPDATE 权限），跳过该序列的启动检查"
            );
            continue;
        };
        if used < next {
            continue;
        }
        let error = SchemaCheckError::SequenceBehind {
            sequence: item.sequence.to_owned(),
            next,
            table: table.to_owned(),
            column: column.to_owned(),
            used,
        };
        if !item.warn_only {
            return Err(error);
        }
        tracing::warn!("{error}");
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
