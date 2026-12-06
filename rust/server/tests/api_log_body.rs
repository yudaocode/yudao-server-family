//! API 访问日志不改变请求：超过日志采样上限的请求体原样交给处理器；请求体总上限显式报错；
//! 站内信未读数轮询按 Java `@ApiAccessLog(enable = false)` 不记访问日志。

mod common;

use axum::body::Body;
use axum::http::{Method, Request, header};
use serde_json::{Value, json};

use common::{Fixture, TestApp, query};

fn login_request(tenant_id: i64, body: Vec<u8>) -> Request<Body> {
    Request::builder()
        .method(Method::POST)
        .uri("/admin-api/system/auth/login")
        .header("tenant-id", tenant_id.to_string())
        .header(header::CONTENT_TYPE, "application/json")
        .body(Body::from(body))
        .unwrap()
}

/// 登录请求体后补 `padding` 个空格：仍是合法 JSON。
fn padded_login(username: &str, password: &str, padding: usize) -> Vec<u8> {
    let mut body =
        serde_json::to_vec(&json!({"username": username, "password": password})).unwrap();
    body.resize(body.len() + padding, b' ');
    body
}

/// 某租户某地址的访问日志：(`request_params.body` 解析后的值, `result_code`)，按内容排序。
async fn access_logs(app: &TestApp, tenant_id: i64, url: &str) -> Vec<(Value, i32)> {
    let rows = query(
        &app.db,
        "SELECT request_params, result_code FROM infra_api_access_log WHERE tenant_id = ? AND request_url = ?",
        vec![tenant_id.into(), url.into()],
    )
    .await;
    let mut logs: Vec<(Value, i32)> = rows
        .into_iter()
        .map(|row| {
            let params: String = row.try_get("", "request_params").unwrap();
            let params: Value = serde_json::from_str(&params).unwrap();
            let body = params["body"]
                .as_str()
                .map(|text| serde_json::from_str(text).unwrap())
                .unwrap_or(Value::Null);
            (body, row.try_get("", "result_code").unwrap())
        })
        .collect();
    logs.sort_by_key(|(body, code)| (body.to_string(), *code));
    logs
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn request_body_reaches_handler_and_polling_skips_access_log() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("apilog-body");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    fixture
        .user(&app.db, tenant, "rustapilog", "pass1234", 0)
        .await;

    // 1. 普通登录：日志记录脱敏后的 body
    let body = app
        .call(login_request(
            tenant,
            padded_login("rustapilog", "pass1234", 0),
        ))
        .await;
    assert_eq!(body["code"], 0, "{body}");
    let token = body["data"]["accessToken"].as_str().unwrap().to_owned();

    // 2. 1.5 MB（超过日志 1 MB 采样上限）：处理器读到完整请求体，登录成功；日志 body 为 null
    let body = app
        .call(login_request(
            tenant,
            padded_login("rustapilog", "pass1234", 1_536 * 1024),
        ))
        .await;
    assert_eq!(body["code"], 0, "{body}");

    // 3. 超过 32 MB 请求体上限：显式 400
    let body = app
        .call(login_request(
            tenant,
            padded_login("rustapilog", "pass1234", 33 * 1024 * 1024),
        ))
        .await;
    assert_eq!(
        (body["code"].as_i64(), body["msg"].as_str()),
        (Some(400), Some("请求体过大，请调整后重试")),
        "{body}"
    );

    // 4. 未读数轮询不记访问日志；未读列表照记
    let auth = format!("Bearer {token}");
    let headers = [("tenant-id", tenant.to_string()), ("Authorization", auth)];
    let headers: Vec<(&str, &str)> = headers.iter().map(|(k, v)| (*k, v.as_str())).collect();
    for _ in 0..2 {
        let body = app
            .get(
                "/admin-api/system/notify-message/get-unread-count",
                &headers,
            )
            .await;
        assert_eq!(body["code"], 0, "{body}");
    }
    let body = app
        .get("/admin-api/system/notify-message/get-unread-list", &headers)
        .await;
    assert_eq!(body["code"], 0, "{body}");

    // 访问日志异步写入
    let mut logins = Vec::new();
    for _ in 0..50 {
        logins = access_logs(&app, tenant, "/admin-api/system/auth/login").await;
        if logins.len() >= 3
            && !access_logs(
                &app,
                tenant,
                "/admin-api/system/notify-message/get-unread-list",
            )
            .await
            .is_empty()
        {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
    // 普通登录记脱敏 body；超过采样上限（成功）与超过请求体上限（400）都不记 body
    assert_eq!(
        logins,
        vec![
            (Value::Null, 0),
            (Value::Null, 400),
            (json!({"username": "rustapilog"}), 0),
        ]
    );
    assert_eq!(
        access_logs(
            &app,
            tenant,
            "/admin-api/system/notify-message/get-unread-list"
        )
        .await
        .len(),
        1
    );
    assert!(
        access_logs(
            &app,
            tenant,
            "/admin-api/system/notify-message/get-unread-count"
        )
        .await
        .is_empty()
    );
    fixture.cleanup(&app.db).await;
    common::execute(
        &app.db,
        "DELETE FROM infra_api_access_log WHERE tenant_id = ?",
        vec![tenant.into()],
    )
    .await;
}
