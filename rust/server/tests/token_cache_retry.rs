//! 禁用用户后清理令牌缓存时连接刚好断开：重试一次，缓存照样删掉（Java `removeAdminUserTokens`）。
//!
//! 用 `CLIENT KILL` 断开应用的 Redis 连接。单独一个测试二进制，避免断开其它用例的连接。

mod common;

use axum::http::Method;
use redis::AsyncCommands;
use serde_json::json;

use common::{Fixture, TestApp, connect_redis};

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn disabled_user_cache_is_cleared_after_redis_disconnect() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("tok-retry");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin = fixture
        .user(&app.db, tenant, "rustretryadmin", "pass1234", 0)
        .await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, admin, role).await;
    let user = fixture
        .user(&app.db, tenant, "rustretryuser", "pass1234", 0)
        .await;
    let header = tenant.to_string();
    let login = |username: &'static str| {
        let (app, header) = (&app, &header);
        async move {
            let body = app
                .post_json(
                    "/admin-api/system/auth/login",
                    &[("tenant-id", header.as_str())],
                    &json!({"username": username, "password": "pass1234"}),
                )
                .await;
            assert_eq!(body["code"], 0, "{body}");
            body["data"]["accessToken"].as_str().unwrap().to_owned()
        }
    };
    let admin_auth = format!("Bearer {}", login("rustretryadmin").await);
    let key = format!("oauth2_access_token:{}", login("rustretryuser").await);

    // 另一条连接：断开应用的连接，之后直接看缓存
    let mut other = connect_redis().await;
    let cached: bool = other.exists(&key).await.unwrap();
    assert!(cached, "登录后应有缓存");
    let killed: i64 = redis::cmd("CLIENT")
        .arg("KILL")
        .arg("TYPE")
        .arg("normal")
        .query_async(&mut other)
        .await
        .unwrap();
    assert!(killed >= 1, "应断开应用的连接");

    let body = app
        .send(
            Method::PUT,
            "/admin-api/system/user/update-status",
            &[
                ("tenant-id", header.as_str()),
                ("Authorization", admin_auth.as_str()),
            ],
            Some(&json!({"id": user, "status": 1})),
        )
        .await;
    assert_eq!(body["code"], 0, "{body}");
    let cached: bool = other.exists(&key).await.unwrap();
    assert!(!cached, "禁用后缓存应删除");

    fixture.cleanup(&app.db).await;
}
