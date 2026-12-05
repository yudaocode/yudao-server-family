//! 方言差异的通用辅助，对应 Java `DbTypeEnum` 与 `MyBatisUtils`。表名和条件由各 repo 给出。

use sea_orm::DbBackend;
use sea_orm::sea_query::{Expr, Value};

/// `column` 是逗号分隔的列表，判断其中含有 `value`，对应 `MyBatisUtils.findInSet`。
///
/// - MySQL：`FIND_IN_SET(?, column) <> 0`
/// - PostgreSQL：`POSITION(',' || CAST($1 AS VARCHAR) || ',' IN ',' || column || ',') > 0`
///
/// 占位符按方言写：SeaQuery 的 PostgreSQL 构建器只把 `$N` 识别为参数，`?` 会原样留在 SQL 里。
/// `column` 是受信任的列名（由 repo 写死），不能来自请求。
pub fn find_in_set(backend: DbBackend, column: &'static str, value: impl Into<Value>) -> Expr {
    let template = match backend {
        DbBackend::Postgres => {
            format!("POSITION(',' || CAST($1 AS VARCHAR) || ',' IN ',' || {column} || ',') > 0")
        }
        _ => format!("FIND_IN_SET(?, {column}) <> 0"),
    };
    Expr::cust_with_values(template, [value.into()])
}

#[cfg(test)]
mod tests {
    use sea_orm::sea_query::{Alias, Query};

    use super::*;

    fn render(backend: DbBackend) -> sea_orm::Statement {
        let query = Query::select()
            .expr(Expr::val(1))
            .from(Alias::new("t"))
            .and_where(find_in_set(backend, "ids", 5_i64))
            .to_owned();
        backend.build(&query)
    }

    #[test]
    fn find_in_set_binds_value_per_dialect() {
        let mysql = render(DbBackend::MySql);
        assert_eq!(
            mysql.sql,
            "SELECT ? FROM `t` WHERE FIND_IN_SET(?, ids) <> 0"
        );
        let postgres = render(DbBackend::Postgres);
        assert_eq!(
            postgres.sql,
            r#"SELECT $1 FROM "t" WHERE POSITION(',' || CAST($2 AS VARCHAR) || ',' IN ',' || ids || ',') > 0"#
        );
        for statement in [mysql, postgres] {
            let values = statement.values.expect("参数已绑定").0;
            assert_eq!(values, vec![Value::from(1), Value::from(5_i64)]);
        }
    }
}
