//! 令牌缓存写入失败（Redis 拒绝写入）时，数据库已提交的登录与刷新照常成功，令牌可用。
//!
//! 用 `CONFIG SET maxmemory` + `noeviction` 让专用测试 Redis 拒绝写入（读、删仍可用），结束时恢复。
//! 单独一个测试二进制，避免与其它用例同时改动 Redis 配置。

mod common;

use axum::http::Method;
use redis::AsyncCommands;
use serde_json::json;

use common::{Fixture, TestApp};

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn token_cache_failure_does_not_fail_committed_login_and_refresh() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("tok-cache");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    fixture
        .user(&app.db, tenant, "rustcachefault", "pass1234", 0)
        .await;
    let header = tenant.to_string();
    let mut redis = app.redis.clone();
    let original: Vec<String> = redis::cmd("CONFIG")
        .arg("GET")
        .arg("maxmemory-policy")
        .query_async(&mut redis)
        .await
        .unwrap();
    let _: () = redis::cmd("CONFIG")
        .arg("SET")
        .arg("maxmemory-policy")
        .arg("noeviction")
        .query_async(&mut redis)
        .await
        .unwrap();
    let _: () = redis::cmd("CONFIG")
        .arg("SET")
        .arg("maxmemory")
        .arg("1")
        .query_async(&mut redis)
        .await
        .unwrap();
    // 确认 Redis 确实拒绝写入
    let probe: redis::RedisResult<()> = redis.set("rust-it-probe", "x").await;

    let login = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", header.as_str())],
            &json!({"username": "rustcachefault", "password": "pass1234"}),
        )
        .await;
    let refreshed = match login["data"]["refreshToken"].as_str() {
        Some(refresh) => Some(
            app.send(
                Method::POST,
                &format!("/admin-api/system/auth/refresh-token?refreshToken={refresh}"),
                &[("tenant-id", header.as_str())],
                None,
            )
            .await,
        ),
        None => None,
    };

    let _: () = redis::cmd("CONFIG")
        .arg("SET")
        .arg("maxmemory")
        .arg("0")
        .query_async(&mut redis)
        .await
        .unwrap();
    let _: () = redis::cmd("CONFIG")
        .arg("SET")
        .arg("maxmemory-policy")
        .arg(&original[1])
        .query_async(&mut redis)
        .await
        .unwrap();

    assert!(probe.is_err(), "Redis 应拒绝写入");
    assert_eq!(login["code"], 0, "{login}");
    let refreshed = refreshed.unwrap();
    assert_eq!(refreshed["code"], 0, "{refreshed}");
    let access = refreshed["data"]["accessToken"].as_str().unwrap();
    let exists: bool = redis
        .exists(format!("oauth2_access_token:{access}"))
        .await
        .unwrap();
    assert!(!exists, "缓存未写入");
    // 数据库为准：令牌可用
    let info = app
        .get(
            "/admin-api/system/auth/get-permission-info",
            &[
                ("tenant-id", header.as_str()),
                ("Authorization", &format!("Bearer {access}")),
            ],
        )
        .await;
    assert_eq!(info["code"], 0, "{info}");
    fixture.cleanup(&app.db).await;
}
