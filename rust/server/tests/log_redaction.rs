//! 日志脱敏：查询串里的令牌（`?token=`、`?refreshToken=`）不出现在请求 span、守卫日志与 API 日志里，
//! HTTP、WebSocket（`/infra/ws?token=`）与 SSE（`/infra/sse/connect?token=`）入口都覆盖。
//!
//! 单独一个测试二进制：安装全局 tracing 订阅器，把 TRACE 级输出收集到内存。

mod common;

use std::io::Write;
use std::sync::{Arc, Mutex};

use axum::http::Method;
use serde_json::json;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use yudao_framework::sse::SseConfig;

use common::{Fixture, TestApp, query};

/// 本测试独立的占位值，只用于检查日志存储里没有原值。
const ALIAS_PLACEHOLDER: &str = "rust-log-redact-alias-placeholder";

#[derive(Clone, Default)]
struct Buffer(Arc<Mutex<Vec<u8>>>);

impl Write for Buffer {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.0.lock().unwrap().extend_from_slice(buf);
        Ok(buf.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

impl<'a> tracing_subscriber::fmt::MakeWriter<'a> for Buffer {
    type Writer = Buffer;
    fn make_writer(&'a self) -> Self::Writer {
        self.clone()
    }
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn query_string_credentials_never_reach_logs() {
    let buffer = Buffer::default();
    tracing_subscriber::fmt()
        .with_max_level(tracing::Level::TRACE)
        .with_ansi(false)
        .with_writer(buffer.clone())
        .init();
    let mut app = TestApp::new().await;
    let addr = app
        .serve(yudao_server::AppOptions {
            sse: SseConfig {
                enable: true,
                ..SseConfig::default()
            },
            ..yudao_server::AppOptions::default()
        })
        .await;
    let fixture = Fixture::new("log-redact");
    fixture.cleanup(&app.db).await;
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    fixture
        .user(&app.db, tenant_a, "rustredact", "pass1234", 0)
        .await;
    let login = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", &tenant_a.to_string())],
            &json!({"username": "rustredact", "password": "pass1234"}),
        )
        .await;
    let access = login["data"]["accessToken"].as_str().unwrap().to_owned();
    let refresh = login["data"]["refreshToken"].as_str().unwrap().to_owned();

    // 1. 未传租户（守卫 error 日志）
    let body = app
        .send(
            Method::POST,
            &format!("/admin-api/system/auth/refresh-token?refreshToken={refresh}"),
            &[],
            None,
        )
        .await;
    assert_eq!(body["code"], 400);
    // 2. 越权访问其它租户（守卫 error 日志）
    let body = app
        .get(
            &format!("/admin-api/system/user/page?pageNo=1&pageSize=10&token={access}"),
            &[("tenant-id", &tenant_b.to_string())],
        )
        .await;
    assert_eq!(body["code"], 403);
    // 3. 没有权限（守卫 warn 日志）
    let body = app
        .get(
            &format!("/admin-api/system/user/page?pageNo=1&pageSize=10&token={access}"),
            &[("tenant-id", &tenant_a.to_string())],
        )
        .await;
    assert_eq!(body["code"], 403);
    // 3b. 敏感键的数组后缀别名（框架按 `name[]`、`name[0]` 取参）：独立占位值，不应进入日志存储
    let body = app
        .get(
            &format!(
                "/admin-api/system/user/page?pageNo=1&pageSize=10&password%5B%5D={ALIAS_PLACEHOLDER}\
                 &refreshToken[]={ALIAS_PLACEHOLDER}&secret[0]={ALIAS_PLACEHOLDER}"
            ),
            &[
                ("tenant-id", &tenant_a.to_string()),
                ("Authorization", &format!("Bearer {access}")),
            ],
        )
        .await;
    assert_eq!(body["code"], 403);
    // 4. 跨租户刷新（令牌模块 warn 日志）
    let body = app
        .send(
            Method::POST,
            &format!("/admin-api/system/auth/refresh-token?refreshToken={refresh}"),
            &[("tenant-id", &tenant_b.to_string())],
            None,
        )
        .await;
    assert_eq!(body["msg"], "无效的刷新令牌");
    // 5. WebSocket 与 SSE：令牌在查询串里（原始 TCP，避免客户端库自己的日志混入）
    for (path, expect) in [
        (format!("/infra/ws?token={refresh}"), "HTTP/1.1 101"),
        (
            format!("/infra/sse/connect?clientId=redact&token={access}"),
            "connected",
        ),
        (
            // Java `ResponseEntity.badRequest().build()`：HTTP 400、空响应体
            format!("/infra/sse/connect?clientId=bad%20id&token={access}"),
            "HTTP/1.1 400 Bad Request",
        ),
        // 无效令牌按匿名处理，Java 的握手拦截器拒绝升级，响应 200。
        (format!("/infra/ws?token={refresh}x"), "HTTP/1.1 200 OK"),
    ] {
        let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
        let request = format!(
            "GET {path} HTTP/1.1\r\nHost: {addr}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\
             Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
        );
        let request = if path.starts_with("/infra/sse") {
            format!("GET {path} HTTP/1.1\r\nHost: {addr}\r\nAccept: text/event-stream\r\n\r\n")
        } else {
            request
        };
        stream.write_all(request.as_bytes()).await.unwrap();
        // 失败提示也不能输出携带令牌的查询串或响应内容。
        let endpoint = path.split('?').next().unwrap();
        let mut seen = String::new();
        let mut chunk = [0u8; 4096];
        let deadline = tokio::time::Instant::now() + std::time::Duration::from_secs(3);
        while !seen.contains(expect) {
            let remaining = deadline
                .checked_duration_since(tokio::time::Instant::now())
                .unwrap_or_else(|| panic!("{endpoint} 没有读到 {expect}"));
            match tokio::time::timeout(remaining, stream.read(&mut chunk)).await {
                Ok(Ok(n)) if n > 0 => seen.push_str(&String::from_utf8_lossy(&chunk[..n])),
                _ => panic!("{endpoint} 没有读到 {expect}"),
            }
        }
    }
    // API 日志异步写入，等一会儿
    tokio::time::sleep(std::time::Duration::from_millis(800)).await;

    let logs = String::from_utf8(buffer.0.lock().unwrap().clone()).unwrap();
    for expected in [
        "未传递租户编号",
        "越权访问租户",
        "没有该操作权限",
        "刷新令牌不属于请求租户",
        "/admin-api/system/user/page",
        "/infra/ws",
        "/infra/sse/connect",
    ] {
        assert!(logs.contains(expected), "日志应包含 {expected}");
    }
    for secret in [&access, &refresh] {
        assert!(!logs.contains(secret.as_str()), "日志里出现了令牌");
    }
    // API 访问日志：只记路径，参数按 Java 脱敏键删除令牌
    let rows = query(
        &app.db,
        "SELECT request_url, request_params FROM infra_api_access_log WHERE tenant_id IN (?, ?)",
        vec![tenant_a.into(), tenant_b.into()],
    )
    .await;
    assert!(!rows.is_empty());
    let mut alias_logged = false;
    for row in rows {
        let url: String = row.try_get("", "request_url").unwrap();
        let params: String = row.try_get("", "request_params").unwrap();
        assert!(!url.contains('?'), "访问日志 URL 带有查询串");
        assert!(
            !params.contains(&access) && !params.contains(&refresh),
            "访问日志参数里出现了令牌"
        );
        assert!(
            !params.contains(ALIAS_PLACEHOLDER),
            "访问日志参数里出现了占位值"
        );
        alias_logged |= url == "/admin-api/system/user/page" && params.contains("pageSize");
    }
    assert!(alias_logged, "别名请求应写入访问日志");
    let errors = query(
        &app.db,
        "SELECT request_params FROM infra_api_error_log WHERE request_params LIKE ?",
        vec![format!("%{ALIAS_PLACEHOLDER}%").into()],
    )
    .await;
    assert!(errors.is_empty(), "错误日志里出现了占位值");
    fixture.cleanup(&app.db).await;
}
