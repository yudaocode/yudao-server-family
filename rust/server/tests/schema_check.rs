//! 启动时的只读表结构检查，连接真实 MySQL。

mod common;

use yudao_framework::db::{SchemaCheckError, TableColumns, check_columns};

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL 指向用 sql/mysql/ruoyi-vue-pro.sql 初始化的专用 MySQL"]
async fn family_init_schema_passes() {
    let db = common::connect().await;
    yudao_server::check_schema(&db)
        .await
        .expect("用 sql/mysql/ruoyi-vue-pro.sql 初始化的库应通过检查");
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL 指向用 sql/mysql/ruoyi-vue-pro.sql 初始化的专用 MySQL"]
async fn reports_missing_tables_and_columns() {
    let db = common::connect().await;
    let required = [
        TableColumns {
            table: "system_tenant".to_owned(),
            columns: vec!["id".to_owned(), "rust_it_missing_column".to_owned()],
        },
        TableColumns {
            table: "rust_it_missing_table".to_owned(),
            columns: vec!["id".to_owned()],
        },
    ];

    match check_columns(&db, &required).await {
        Err(SchemaCheckError::Missing(missing)) => assert_eq!(
            missing,
            [
                "system_tenant.rust_it_missing_column",
                "rust_it_missing_table.id"
            ]
        ),
        other => panic!("应报告缺失项，实际为 {other:?}"),
    }
}
