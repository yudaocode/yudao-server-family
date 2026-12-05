//! 方言差异的通用辅助，对应 Java `DbTypeEnum` 与 `MyBatisUtils`。表名和条件由各 repo 给出。

use sea_orm::sea_query::{Expr, Value};
use sea_orm::{DbBackend, EntityTrait, IdenStatic, Iterable, QuerySelect, Select};

/// 主键是 `BIGINT UNSIGNED` 的表（如 `system_social_user`）按 `i64` 读取：sqlx 的 MySQL 驱动不把无符号列
/// 解码成 `i64`，这里在 MySQL 下把 `id` 列改成 `CAST(... AS SIGNED)`（同名别名），其余列不变。
/// PostgreSQL 的主键本就是有符号 `bigint`，原样返回。表名来自 entity，不来自请求。
pub fn signed_id_select<E: EntityTrait>(backend: DbBackend, select: Select<E>) -> Select<E> {
    if backend != DbBackend::MySql {
        return select;
    }
    let table = E::default().table_name().to_owned();
    let mut select = select.select_only();
    for column in E::Column::iter() {
        if column.as_str() == "id" {
            select = select.column_as(Expr::cust(format!("CAST(`{table}`.`id` AS SIGNED)")), "id");
        } else {
            select = select.column(column);
        }
    }
    select
}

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

    mod unsigned {
        use sea_orm::entity::prelude::*;

        #[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
        #[sea_orm(table_name = "t_unsigned")]
        pub struct Model {
            #[sea_orm(primary_key)]
            pub id: i64,
            pub name: String,
        }

        #[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
        pub enum Relation {}

        impl ActiveModelBehavior for ActiveModel {}
    }

    #[test]
    fn signed_id_select_casts_only_on_mysql() {
        use sea_orm::{EntityTrait, QueryTrait};
        let mysql = signed_id_select(DbBackend::MySql, unsigned::Entity::find())
            .build(DbBackend::MySql)
            .sql;
        assert_eq!(
            mysql,
            "SELECT CAST(`t_unsigned`.`id` AS SIGNED) AS `id`, `t_unsigned`.`name` FROM `t_unsigned`"
        );
        let postgres = signed_id_select(DbBackend::Postgres, unsigned::Entity::find())
            .build(DbBackend::Postgres)
            .sql;
        assert_eq!(
            postgres,
            r#"SELECT "t_unsigned"."id", "t_unsigned"."name" FROM "t_unsigned""#
        );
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
