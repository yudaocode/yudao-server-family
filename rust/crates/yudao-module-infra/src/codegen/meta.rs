//! 读取数据库表结构，对应 Java `DatabaseTableServiceImpl`（MyBatis Plus Generator 基于 JDBC `DatabaseMetaData`）。
//!
//! MySQL 通过 `information_schema` 读取，类型名与 Connector/J 9.x（`useInformationSchema=true`、
//! `tinyInt1isBit=true`、`yearIsDateType=true`）报告的 JDBC 类型一致，Java 类型按 MyBatis Plus Generator
//! `TypeRegistry`（`DateType.TIME_PACK`）换算。对照结果来自 Java 对同一批 MySQL 8.4 表的实际读取：
//! `tinyint(1)`/`bool` 为 `BIT`（Boolean），`float` 为 `REAL`，`json`/`text` 为 `LONGVARCHAR`，`enum`/`set` 为
//! `CHAR`，`year` 为 `DATE`（LocalDate），`tinytext` 为 `VARCHAR`，`tinyblob` 为 `VARBINARY`。
//!
//! 表过滤：只取普通表（跳过视图）；列表时排除工作流、定时任务、Oracle 系统表和带 `$` 的表名；按名查询时
//! 用表名做「忽略大小写相等或正则全匹配」（Java 把表名当正则用）。结果按表名排序。

use regex::Regex;
use sea_orm::{ConnectionTrait, DbBackend, Statement};
use yudao_framework::{Error, Result};

/// 列表时排除的表名（Java `StrategyConfig.addExclude`）。
const EXCLUDES: [&str; 3] = [
    r"ACT_[\S\s]+|QRTZ_[\S\s]+|FLW_[\S\s]+|act_[\S\s]+|qrtz_[\S\s]+|flw_[\S\s]+",
    r"IMPDP_[\S\s]+|ALL_[\S\s]+|HS_[\S\s]+|impdp_[\S\s]+|all_[\S\s]+|hs_[\S\s]+",
    r"[\S\s]+\$[\S\s]+|[\S\s]+\$",
];

/// 表（只含名称与注释）。
#[derive(Debug, Clone)]
pub(crate) struct DbTable {
    pub name: String,
    pub comment: String,
}

/// 字段，对应 MyBatis Plus Generator `TableField` 里 codegen 用到的部分。
#[derive(Debug, Clone)]
pub(crate) struct DbField {
    pub name: String,
    /// `JdbcType.name()`，如 `BIGINT`、`VARCHAR`。
    pub jdbc_type: &'static str,
    /// `DbColumnType.getType()`，如 `Long`、`String`。
    pub java_type: &'static str,
    pub property_name: String,
    pub nullable: bool,
    pub key_flag: bool,
    pub comment: String,
}

/// 表结构，对应 `TableInfo`。
#[derive(Debug, Clone)]
pub(crate) struct DbTableInfo {
    pub name: String,
    pub comment: String,
    pub have_primary_key: bool,
    pub fields: Vec<DbField>,
}

/// `DatabaseMetaDataWrapper.formatComment`：空白注释为空串，`\r\n` 换成制表符。
fn format_comment(comment: Option<String>) -> String {
    match comment {
        Some(comment) if !comment.chars().all(char::is_whitespace) => comment.replace("\r\n", "\t"),
        _ => String::new(),
    }
}

/// MyBatis Plus `StrategyConfig.tableNameMatches`：忽略大小写相等，或作为正则全匹配。
fn table_name_matches(pattern: &str, table: &str) -> Result<bool> {
    if pattern.to_lowercase() == table.to_lowercase() {
        return Ok(true);
    }
    let regex = Regex::new(&format!("^(?:{pattern})$"))
        .map_err(|error| Error::internal(format!("表名不是合法的正则：{error}")))?;
    Ok(regex.is_match(table))
}

/// MyBatis Plus `NamingStrategy.underlineToCamel`。
pub(crate) fn underline_to_camel(name: &str) -> String {
    if name.chars().all(char::is_whitespace) {
        return String::new();
    }
    let capital_mode = name
        .chars()
        .all(|c| c.is_ascii_digit() || c.is_ascii_uppercase() || c == '/' || c == '_');
    let mixed_mode =
        name.chars().any(|c| c.is_ascii_uppercase()) && name.chars().any(|c| c == '/' || c == '_');
    let lowered;
    let name = if capital_mode || mixed_mode {
        lowered = name.to_lowercase();
        lowered.as_str()
    } else {
        name
    };
    let mut result = String::new();
    for part in name.split('_').filter(|part| !part.trim().is_empty()) {
        let mut chars = part.chars();
        let first = chars.next().expect("非空片段");
        if result.is_empty() {
            result.extend(first.to_lowercase());
        } else {
            result.extend(first.to_uppercase());
        }
        result.push_str(chars.as_str());
    }
    result
}

/// MySQL 列的 JDBC 类型名（Connector/J `MysqlType` 对应的 `java.sql.Types`）。
fn mysql_jdbc_type(data_type: &str, column_type: &str) -> &'static str {
    match data_type {
        "bit" => "BIT",
        "tinyint" if column_type.starts_with("tinyint(1)") => "BIT",
        "tinyint" => "TINYINT",
        "smallint" => "SMALLINT",
        "mediumint" | "int" | "integer" => "INTEGER",
        "bigint" => "BIGINT",
        "float" => "REAL",
        "double" | "real" => "DOUBLE",
        "decimal" | "numeric" => "DECIMAL",
        "date" | "year" => "DATE",
        "datetime" | "timestamp" => "TIMESTAMP",
        "time" => "TIME",
        "char" | "enum" | "set" => "CHAR",
        "varchar" | "tinytext" => "VARCHAR",
        "text" | "mediumtext" | "longtext" | "json" => "LONGVARCHAR",
        "binary" => "BINARY",
        "varbinary" | "tinyblob" => "VARBINARY",
        "blob" | "mediumblob" | "longblob" => "LONGVARBINARY",
        "geometry" | "point" | "linestring" | "polygon" | "multipoint" | "multilinestring"
        | "multipolygon" | "geometrycollection" | "geomcollection" => "BINARY",
        _ => "OTHER",
    }
}

/// MyBatis Plus Generator `TypeRegistry.getColumnType`（`DateType.TIME_PACK`）。
fn java_type(jdbc_type: &str, length: i64, scale: i64) -> &'static str {
    match jdbc_type {
        "BIT" if length > 1 => "byte[]",
        "BIT" | "BOOLEAN" => "Boolean",
        "TINYINT" => "Byte",
        "SMALLINT" => "Short",
        "INTEGER" => "Integer",
        "BIGINT" => "Long",
        "FLOAT" | "REAL" | "DOUBLE" => "Double",
        "DECIMAL" | "NUMERIC" if scale > 0 || length > 18 => "BigDecimal",
        "DECIMAL" | "NUMERIC" if length > 9 => "Long",
        "DECIMAL" | "NUMERIC" if length > 4 => "Integer",
        "DECIMAL" | "NUMERIC" => "Short",
        "DATE" => "LocalDate",
        "TIME" => "LocalTime",
        "TIMESTAMP" => "LocalDateTime",
        "CHAR" | "VARCHAR" | "LONGVARCHAR" | "NCHAR" | "NVARCHAR" | "LONGNVARCHAR" | "CLOB"
        | "NCLOB" => "String",
        "BINARY" | "VARBINARY" | "LONGVARBINARY" | "BLOB" => "byte[]",
        _ => "Object",
    }
}

fn mysql(sql: &str, values: Vec<sea_orm::Value>) -> Statement {
    Statement::from_sql_and_values(DbBackend::MySql, sql, values)
}

fn ensure_mysql<C: ConnectionTrait>(db: &C) -> Result<()> {
    if db.get_database_backend() != DbBackend::MySql {
        return Err(Error::internal("代码生成暂只支持读取 MySQL 数据源的表结构"));
    }
    Ok(())
}

/// 当前库的全部普通表（名称、注释），不排除任何表。
async fn all_tables<C: ConnectionTrait>(db: &C) -> Result<Vec<DbTable>> {
    ensure_mysql(db)?;
    let rows = db
        .query_all_raw(mysql(
            "SELECT CAST(TABLE_NAME AS CHAR) AS name, CAST(TABLE_COMMENT AS CHAR) AS comment \
             FROM information_schema.TABLES \
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE' \
             ORDER BY TABLE_NAME",
            Vec::new(),
        ))
        .await?;
    rows.into_iter()
        .map(|row| {
            Ok(DbTable {
                name: row.try_get("", "name")?,
                comment: format_comment(row.try_get("", "comment")?),
            })
        })
        .collect()
}

/// 表列表，对应 `getTableList0(id, null)`：排除系统表后按表名排序（不读取字段）。
pub(crate) async fn list_tables<C: ConnectionTrait>(db: &C) -> Result<Vec<DbTable>> {
    let mut tables = Vec::new();
    for table in all_tables(db).await? {
        let mut excluded = false;
        for pattern in EXCLUDES {
            if table_name_matches(pattern, &table.name)? {
                excluded = true;
                break;
            }
        }
        if !excluded {
            tables.push(table);
        }
    }
    tables.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(tables)
}

/// 单表结构，对应 `getTable(id, name)`：按名匹配后排序取第一张。
pub(crate) async fn get_table<C: ConnectionTrait>(
    db: &C,
    name: &str,
) -> Result<Option<DbTableInfo>> {
    let mut matched = Vec::new();
    for table in all_tables(db).await? {
        if table_name_matches(name, &table.name)? {
            matched.push(table);
        }
    }
    matched.sort_by(|a, b| a.name.cmp(&b.name));
    let Some(table) = matched.into_iter().next() else {
        return Ok(None);
    };
    let primary_keys: Vec<String> = db
        .query_all_raw(mysql(
            "SELECT CAST(COLUMN_NAME AS CHAR) AS name FROM information_schema.KEY_COLUMN_USAGE \
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? AND CONSTRAINT_NAME = 'PRIMARY'",
            vec![table.name.clone().into()],
        ))
        .await?
        .into_iter()
        .map(|row| row.try_get("", "name"))
        .collect::<std::result::Result<_, _>>()?;
    let rows = db
        .query_all_raw(mysql(
            "SELECT CAST(COLUMN_NAME AS CHAR) AS name, CAST(DATA_TYPE AS CHAR) AS data_type, \
             CAST(COLUMN_TYPE AS CHAR) AS column_type, CAST(IS_NULLABLE AS CHAR) AS is_nullable, \
             CAST(COLUMN_COMMENT AS CHAR) AS comment, \
             CAST(NUMERIC_PRECISION AS SIGNED) AS numeric_precision, \
             CAST(NUMERIC_SCALE AS SIGNED) AS numeric_scale \
             FROM information_schema.COLUMNS \
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? ORDER BY ORDINAL_POSITION",
            vec![table.name.clone().into()],
        ))
        .await?;
    let mut fields: Vec<DbField> = Vec::new();
    for row in rows {
        let name: String = row.try_get("", "name")?;
        // Java 以小写列名为键收集，忽略大小写重名的后一列覆盖前一列
        let data_type: String = row.try_get::<String>("", "data_type")?.to_lowercase();
        let column_type: String = row.try_get::<String>("", "column_type")?.to_lowercase();
        let jdbc_type = mysql_jdbc_type(&data_type, &column_type);
        let precision: Option<i64> = row.try_get("", "numeric_precision")?;
        let scale: Option<i64> = row.try_get("", "numeric_scale")?;
        let length = if jdbc_type == "BIT" && data_type == "tinyint" {
            1
        } else {
            precision.unwrap_or(0)
        };
        let field = DbField {
            key_flag: primary_keys.contains(&name),
            jdbc_type,
            java_type: java_type(jdbc_type, length, scale.unwrap_or(0)),
            property_name: underline_to_camel(&name),
            nullable: row.try_get::<String>("", "is_nullable")? == "YES",
            comment: format_comment(row.try_get("", "comment")?),
            name,
        };
        match fields
            .iter_mut()
            .find(|existing| existing.name.to_lowercase() == field.name.to_lowercase())
        {
            Some(existing) => *existing = field,
            None => fields.push(field),
        }
    }
    Ok(Some(DbTableInfo {
        have_primary_key: fields.iter().any(|field| field.key_flag),
        name: table.name,
        comment: table.comment,
        fields,
    }))
}

/// yudao `JdbcUtils.getDbType`（MyBatis Plus 3.5.18 的识别顺序；HighGo、openGauss、GaussDB 归为 PostgreSQL）。
/// 本服务的主库连接串没有 `jdbc:` 前缀，按 `jdbc:{scheme}:` 识别。
pub(crate) fn db_type_of_url(url: &str) -> &'static str {
    let mut url = url.trim().to_lowercase();
    if !url.starts_with("jdbc:")
        && let Some((scheme, rest)) = url.split_once("://")
    {
        let scheme = match scheme {
            "postgres" => "postgresql",
            other => other,
        };
        url = format!("jdbc:{scheme}://{rest}");
    }
    let has = |needle: &str| url.contains(needle);
    let regex_find = |pattern: &str| Regex::new(pattern).is_ok_and(|regex| regex.is_match(&url));
    let db_type = if has(":mysql:") || has(":cobar:") {
        "MYSQL"
    } else if has(":mariadb:") {
        "MARIADB"
    } else if has(":oracle:") {
        "ORACLE"
    } else if has(":polardb:") || has(":polardb2:") {
        "POLARDB"
    } else if has(":sqlserver:") || has(":microsoft:") {
        if has(":jtds") {
            "SQL_SERVER2005"
        } else {
            "SQL_SERVER"
        }
    } else if has(":postgresql:") {
        "POSTGRE_SQL"
    } else if has(":hsqldb:") {
        "HSQL"
    } else if has(":db2:") {
        "DB2"
    } else if has(":sqlite:") {
        "SQLITE"
    } else if has(":h2:") {
        "H2"
    } else if has(":lealone:") {
        "LEALONE"
    } else if regex_find(r":dm\d*:") {
        "DM"
    } else if has(":xugu:") {
        "XU_GU"
    } else if regex_find(r":kingbase\d*:") {
        "KINGBASE_ES"
    } else if has(":phoenix:") {
        "PHOENIX"
    } else if has(":zenith:") {
        "GAUSS"
    } else if has(":gaussdb:") {
        "GAUSS_DB"
    } else if has(":gbase:") {
        "GBASE"
    } else if has(":gbasedbt-sqli:") || has(":informix-sqli:") {
        "GBASE_8S"
    } else if has(":gbase8s-pg:") {
        "GBASE8S_PG"
    } else if has(":gbase8c:") {
        "GBASE_8C"
    } else if has(":ch:") || has(":clickhouse:") {
        "CLICK_HOUSE"
    } else if has(":oscar:") {
        "OSCAR"
    } else if has(":sybase:") {
        "SYBASE"
    } else if has(":oceanbase:") {
        "OCEAN_BASE"
    } else if has(":highgo:") {
        "HIGH_GO"
    } else if has(":cubrid:") {
        "CUBRID"
    } else if has(":sundb:") {
        "SUNDB"
    } else if has(":sap:") {
        "SAP_HANA"
    } else if has(":impala:") {
        "IMPALA"
    } else if has(":vertica:") {
        "VERTICA"
    } else if has(":xcloud:") {
        "XCloud"
    } else if has(":firebirdsql:") {
        "FIREBIRD"
    } else if has(":redshift:") {
        "REDSHIFT"
    } else if has(":opengauss:") {
        "OPENGAUSS"
    } else if has(":taos:") || has(":taos-rs:") || has(":taos-ws:") {
        "TDENGINE"
    } else if has(":informix") {
        "INFORMIX"
    } else if has(":sinodb") {
        "SINODB"
    } else if has(":uxdb:") {
        "UXDB"
    } else if has(":trino:") {
        "TRINO"
    } else if has(":presto:") {
        "PRESTO"
    } else if has(":derby:") {
        "DERBY"
    } else if has(":vastbase:") {
        "VASTBASE"
    } else if has(":goldendb:") {
        "GOLDENDB"
    } else if has(":duckdb:") {
        "DUCKDB"
    } else if has(":yasdb:") {
        "YASDB"
    } else if has(":hive2:") || has(":inceptor2:") {
        "HIVE2"
    } else {
        "OTHER"
    };
    match db_type {
        "HIGH_GO" | "OPENGAUSS" | "GAUSS_DB" => "POSTGRE_SQL",
        other => other,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn naming_and_types() {
        assert_eq!(underline_to_camel("create_time"), "createTime");
        assert_eq!(underline_to_camel("USER_ID"), "userId");
        assert_eq!(underline_to_camel("userName"), "userName");
        assert_eq!(underline_to_camel("Id"), "id");
        assert_eq!(underline_to_camel("_a__b_"), "aB");
        assert_eq!(underline_to_camel("c_int_unsigned"), "cIntUnsigned");
        assert_eq!(underline_to_camel("Mixed_Case"), "mixedCase");
        assert_eq!(java_type("DECIMAL", 10, 2), "BigDecimal");
        assert_eq!(java_type("DECIMAL", 10, 0), "Long");
        assert_eq!(java_type("DECIMAL", 5, 0), "Integer");
        assert_eq!(java_type("DECIMAL", 4, 0), "Short");
        assert_eq!(java_type("DECIMAL", 19, 0), "BigDecimal");
        assert_eq!(java_type("BIT", 8, 0), "byte[]");
        assert_eq!(java_type("BIT", 1, 0), "Boolean");
        assert_eq!(mysql_jdbc_type("tinyint", "tinyint(1)"), "BIT");
        assert_eq!(mysql_jdbc_type("tinyint", "tinyint"), "TINYINT");
        assert_eq!(format_comment(Some("  ".into())), "");
        assert_eq!(format_comment(Some("a\r\nb".into())), "a\tb");
        assert_eq!(format_comment(None), "");
    }

    /// 期望值来自 MyBatis Plus 3.5.18.1 `JdbcUtils.getDbType` 的实际运行结果（加上 yudao 的归类）。
    #[test]
    fn db_type_from_url() {
        for (url, expected) in [
            ("jdbc:mysql://h/db", "MYSQL"),
            ("JDBC:MYSQL://H/DB", "MYSQL"),
            ("jdbc:mariadb://h", "MARIADB"),
            ("jdbc:oracle:thin:@h", "ORACLE"),
            ("jdbc:sqlserver2012://h", "OTHER"),
            ("jdbc:sqlserver://h", "SQL_SERVER"),
            ("jdbc:jtds:sqlserver://h", "SQL_SERVER2005"),
            ("jdbc:postgresql://h/db", "POSTGRE_SQL"),
            ("jdbc:dm8://h", "DM"),
            ("jdbc:kingbase8://h", "KINGBASE_ES"),
            ("jdbc:oscar://h", "OSCAR"),
            ("jdbc:oceanbase://h", "OCEAN_BASE"),
            ("jdbc:h2:mem:x", "H2"),
            ("jdbc:highgo://h", "POSTGRE_SQL"),
            ("jdbc:opengauss://h", "POSTGRE_SQL"),
            ("jdbc:gaussdb://h", "POSTGRE_SQL"),
            ("jdbc:greenplum://h", "OTHER"),
            ("mysql://u:p@h:3306/db", "MYSQL"),
            ("postgres://u:p@h/db", "POSTGRE_SQL"),
        ] {
            assert_eq!(db_type_of_url(url), expected, "{url}");
        }
    }
}
