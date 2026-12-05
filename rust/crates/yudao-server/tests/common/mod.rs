//! 真实 MySQL 集成测试的公共部分。
//!
//! 连接 `YUDAO_TEST_DATABASE_URL` 指向的专用库，该库用仓库根 `sql/mysql/ruoyi-vue-pro.sql` 初始化。
//! 用例自己创建和清理数据，不要指向开发或生产库。起库方法见 `rust/AGENTS.md` 第 12 节。

#![allow(dead_code)] // 各测试文件只用到其中一部分

use axum::body::Body;
use axum::http::{Request, StatusCode, header};
use http_body_util::BodyExt;
use sea_orm::{ConnectionTrait, DatabaseConnection, ExecResult, Statement, Value};
use serde_json::Value as Json;
use tower::ServiceExt;

pub const DATABASE_URL_ENV: &str = "YUDAO_TEST_DATABASE_URL";

pub async fn connect() -> DatabaseConnection {
    let url = std::env::var(DATABASE_URL_ENV).unwrap_or_else(|_| {
        panic!("未设置 {DATABASE_URL_ENV}，起库方法见 rust/AGENTS.md 第 12 节")
    });
    yudao_framework::db::connect(&url)
        .await
        .expect("连接测试库失败")
}

pub async fn execute(db: &DatabaseConnection, sql: &str, values: Vec<Value>) -> ExecResult {
    let statement = Statement::from_sql_and_values(db.get_database_backend(), sql, values);
    db.execute_raw(statement).await.expect("执行测试 SQL 失败")
}

/// 以 GET 调用组装好的 app，断言 HTTP 200 与 JSON 内容类型，返回响应体。
pub async fn get_json(db: &DatabaseConnection, uri: &str, headers: &[(&str, &str)]) -> Json {
    let mut request = Request::get(uri);
    for (name, value) in headers {
        request = request.header(*name, *value);
    }
    let response = yudao_server::app(db.clone())
        .oneshot(request.body(Body::empty()).unwrap())
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    assert_eq!(
        response.headers()[header::CONTENT_TYPE],
        "application/json",
        "响应应为 JSON"
    );
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    serde_json::from_slice(&bytes).unwrap()
}

/// 查询参数按 `application/x-www-form-urlencoded` 编码。
pub fn encode(value: &str) -> String {
    form_urlencoded::byte_serialize(value.as_bytes()).collect()
}
