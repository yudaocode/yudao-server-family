//! WebSocket/SSE 长连接的鉴权与生命周期：刷新令牌建连（Java `getAccessToken` 的兜底）、两租户隔离、
//! `clientId` 规则、登出或禁用后按校验间隔断开、SSE 超时结束、SSE 主动关闭接口与停机后拒绝新连接，
//! 以及 SSE 关闭时公告推送静默成功、WebSocket 关闭时 SSE 照常可用。

mod common;

use std::time::Duration;

use axum::http::Method;
use common::{Fixture, TestApp};
use futures_util::{SinkExt, StreamExt};
use serde_json::{Value as Json, json};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio_tungstenite::tungstenite::Message;
use yudao_framework::sse::SseConfig;
use yudao_framework::websocket::WebSocketConfig;

struct Session {
    tenant: String,
    access: String,
    refresh: String,
    auth: String,
}

impl Session {
    fn headers(&self) -> [(&str, &str); 2] {
        [
            ("tenant-id", self.tenant.as_str()),
            ("Authorization", self.auth.as_str()),
        ]
    }

    async fn send(&self, app: &TestApp, method: Method, uri: &str, body: Option<Json>) -> Json {
        app.send(method, uri, &self.headers(), body.as_ref()).await
    }
}

async fn login(app: &TestApp, tenant_id: i64, username: &str) -> Session {
    let tenant = tenant_id.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": username, "password": "pass1234"}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    let access = body["data"]["accessToken"].as_str().unwrap().to_owned();
    Session {
        tenant,
        auth: format!("Bearer {access}"),
        access,
        refresh: body["data"]["refreshToken"].as_str().unwrap().to_owned(),
    }
}

async fn super_admin(app: &TestApp, fixture: &Fixture, tenant: i64, username: &str) -> Session {
    let user = fixture.user(&app.db, tenant, username, "pass1234", 0).await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, user, role).await;
    login(app, tenant, username).await
}

fn ok(body: &Json) -> &Json {
    assert_eq!(body["code"], 0, "{body}");
    &body["data"]
}

type Ws =
    tokio_tungstenite::WebSocketStream<tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>>;

async fn ws_connect(addr: std::net::SocketAddr, token: &str) -> Ws {
    let (ws, _) = tokio_tungstenite::connect_async(format!("ws://{addr}/infra/ws?token={token}"))
        .await
        .unwrap();
    ws
}

/// 读下一条文本帧或关闭帧，超时返回 `None`。
async fn ws_next(ws: &mut Ws, millis: u64) -> Option<Message> {
    let deadline = tokio::time::Instant::now() + Duration::from_millis(millis);
    loop {
        let remaining = deadline.checked_duration_since(tokio::time::Instant::now())?;
        match tokio::time::timeout(remaining, ws.next()).await {
            Ok(Some(Ok(message @ (Message::Text(_) | Message::Close(_))))) => {
                return Some(message);
            }
            Ok(Some(Ok(_))) => continue,
            _ => return None,
        }
    }
}

/// 原始 TCP 上的 SSE 连接，令牌走 `?token=`（与 Vue3 的 EventSource 相同）。
struct SseClient {
    stream: tokio::net::TcpStream,
    buffer: String,
}

impl SseClient {
    async fn connect(addr: std::net::SocketAddr, token: &str, client_id: &str) -> Self {
        let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
        let request = format!(
            "GET /infra/sse/connect?clientId={client_id}&token={token} HTTP/1.1\r\nHost: {addr}\r\nAccept: text/event-stream\r\n\r\n"
        );
        stream.write_all(request.as_bytes()).await.unwrap();
        Self {
            stream,
            buffer: String::new(),
        }
    }

    /// 读到包含 `needle` 为止；连接关闭或超时返回 `false`。
    async fn read_until(&mut self, needle: &str, millis: u64) -> bool {
        let deadline = tokio::time::Instant::now() + Duration::from_millis(millis);
        let mut chunk = [0u8; 4096];
        while !self.buffer.contains(needle) {
            let Some(remaining) = deadline.checked_duration_since(tokio::time::Instant::now())
            else {
                return false;
            };
            match tokio::time::timeout(remaining, self.stream.read(&mut chunk)).await {
                Ok(Ok(0)) | Ok(Err(_)) | Err(_) => return false,
                Ok(Ok(n)) => self.buffer.push_str(&String::from_utf8_lossy(&chunk[..n])),
            }
        }
        true
    }

    /// `connected` 事件里的连接编号。
    fn connection_id(&self) -> String {
        let start = self.buffer.find("\"connectionId\":\"").unwrap() + 16;
        let end = start + self.buffer[start..].find('"').unwrap();
        self.buffer[start..end].to_owned()
    }
}

/// `POST /infra/sse/close`（根路径，不带 `/admin-api`）。
async fn sse_close(app: &TestApp, session: &Session, query: &str) -> Json {
    session
        .send(app, Method::POST, &format!("/infra/sse/close{query}"), None)
        .await
}

#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn long_connections_follow_credentials_and_tenants() {
    let mut app = TestApp::new().await;
    let options = yudao_server::AppOptions {
        websocket: WebSocketConfig {
            credential_check_interval: Duration::from_millis(300),
            ..WebSocketConfig::default()
        },
        sse: SseConfig {
            enable: true,
            credential_check_interval: Duration::from_millis(300),
            emitter_timeout: Duration::from_secs(6),
            ..SseConfig::default()
        },
        ..yudao_server::AppOptions::default()
    };
    let addr = app.serve(options).await;
    let fixture = Fixture::new("push-life");
    fixture.cleanup(&app.db).await;
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let admin_a = super_admin(&app, &fixture, tenant_a, "rustpushadma").await;
    let admin_b = super_admin(&app, &fixture, tenant_b, "rustpushadmb").await;
    let member_id = fixture
        .user(&app.db, tenant_a, "rustpushmem", "pass1234", 0)
        .await;
    let member = login(&app, tenant_a, "rustpushmem").await;

    // 1. WebSocket 用刷新令牌建连（Vue3 的做法），SSE 的 clientId 空串按未传、不合法报 400
    let mut ws_a = ws_connect(addr, &admin_a.refresh).await;
    let mut ws_b = ws_connect(addr, &admin_b.refresh).await;
    let mut sse_a = SseClient::connect(addr, &admin_a.refresh, "").await;
    let mut sse_b = SseClient::connect(addr, &admin_b.access, "tab-1").await;
    assert!(
        sse_a.read_until("connected", 3000).await,
        "{}",
        sse_a.buffer
    );
    assert!(
        sse_b.read_until("connected", 3000).await,
        "{}",
        sse_b.buffer
    );
    // 非空且不合法的 clientId：Java `ResponseEntity.badRequest().build()`，HTTP 400、空响应体
    let mut bad = SseClient::connect(addr, &admin_a.access, "a%20b").await;
    assert!(
        bad.read_until("content-length: 0", 3000).await,
        "{}",
        bad.buffer
    );
    assert!(
        bad.buffer.starts_with("HTTP/1.1 400 Bad Request"),
        "{}",
        bad.buffer
    );

    // 2. 公告推送只到本租户：WebSocket 与 SSE 各一次
    let id = ok(&admin_a
        .send(
            &app,
            Method::POST,
            "/admin-api/system/notice/create",
            Some(json!({"title": "rust-it 推送", "type": 1, "content": "<p>x</p>", "status": 0})),
        )
        .await)
    .clone();
    let id = id
        .as_i64()
        .unwrap_or_else(|| id.as_str().unwrap().parse().unwrap());
    for transport in ["WEBSOCKET", "SSE"] {
        let body = admin_a
            .send(
                &app,
                Method::POST,
                &format!("/admin-api/system/notice/push?id={id}&transport={transport}"),
                None,
            )
            .await;
        assert_eq!(ok(&body), &json!(true));
    }
    let frame = ws_next(&mut ws_a, 3000).await;
    assert!(
        matches!(&frame, Some(Message::Text(text)) if text.contains("notice-push")),
        "{frame:?}"
    );
    assert!(
        sse_a.read_until("notice-push", 3000).await,
        "{}",
        sse_a.buffer
    );
    assert!(ws_next(&mut ws_b, 500).await.is_none(), "B 租户不应收到");
    assert!(
        !sse_b.read_until("notice-push", 500).await,
        "{}",
        sse_b.buffer
    );

    // 3. 登出后，用该会话刷新令牌建立的 WebSocket 在下一次校验时以 4401 关闭
    let body = admin_a
        .send(&app, Method::POST, "/admin-api/system/auth/logout", None)
        .await;
    ok(&body);
    let frame = ws_next(&mut ws_a, 3000).await;
    assert!(
        matches!(&frame, Some(Message::Close(Some(close))) if u16::from(close.code) == 4401 && close.reason == "TOKEN_INVALID"),
        "{frame:?}"
    );
    // SSE 同样以 TOKEN_INVALID 结束
    assert!(
        sse_a.read_until("TOKEN_INVALID", 3000).await,
        "{}",
        sse_a.buffer
    );

    // 4. 账号被禁用后，其 SSE 连接以 TOKEN_INVALID 结束
    let mut sse_member = SseClient::connect(addr, &member.access, "m").await;
    assert!(sse_member.read_until("connected", 3000).await);
    let admin_a = super_admin(&app, &fixture, tenant_a, "rustpushadma2").await;
    let body = admin_a
        .send(
            &app,
            Method::PUT,
            "/admin-api/system/user/update-status",
            Some(json!({"id": member_id, "status": 1})),
        )
        .await;
    ok(&body);
    assert!(
        sse_member.read_until("TOKEN_INVALID", 3000).await,
        "{}",
        sse_member.buffer
    );

    // 5. SSE 到达 emitter 超时直接结束（不发 close 事件），由浏览器重连
    assert!(
        sse_b.read_until("\r\n0\r\n\r\n", 8000).await,
        "{}",
        sse_b.buffer
    );
    assert!(!sse_b.buffer.contains("event:close"), "{}", sse_b.buffer);
    let _ = ws_b.close(None).await;
    fixture.cleanup(&app.db).await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn notice_push_over_disabled_sse_is_a_silent_success() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("push-nosse");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin = super_admin(&app, &fixture, tenant, "rustpushnosse").await;
    let id = ok(&admin
        .send(
            &app,
            Method::POST,
            "/admin-api/system/notice/create",
            Some(json!({"title": "rust-it 静默", "type": 1, "content": "<p>x</p>", "status": 0})),
        )
        .await)
    .clone();
    let id = id
        .as_i64()
        .unwrap_or_else(|| id.as_str().unwrap().parse().unwrap());
    // Java SseSenderApiImpl：发送器未注入时直接返回，接口成功
    let body = admin
        .send(
            &app,
            Method::POST,
            &format!("/admin-api/system/notice/push?id={id}&transport=SSE"),
            None,
        )
        .await;
    assert_eq!(ok(&body), &json!(true));
    // 演示接口仍按 Java 报 501
    let body = admin
        .send(
            &app,
            Method::POST,
            "/admin-api/infra/sse/send-demo",
            Some(json!({"text": "hi"})),
        )
        .await;
    assert_eq!(body["code"], 501, "{body}");
    fixture.cleanup(&app.db).await;
}

/// `POST /infra/sse/close`（Java `SseController#close`）：缺参 400、未知连接 `false`、同租户其他用户与
/// 其它租户关闭本人连接都是 403 且连接保留；本人关闭返回 `true`，连接收到 `close: CLIENT_CLOSE` 后结束并
/// 移出连接表，再关一次为 `false`，同一用户的另一条连接不受影响。
#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn sse_close_only_closes_own_connection() {
    let mut app = TestApp::new().await;
    let options = yudao_server::AppOptions {
        sse: SseConfig {
            enable: true,
            ..SseConfig::default()
        },
        ..yudao_server::AppOptions::default()
    };
    let addr = app.serve(options).await;
    let sse = app.sse.clone().unwrap();
    let fixture = Fixture::new("sse-close");
    fixture.cleanup(&app.db).await;
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let owner = super_admin(&app, &fixture, tenant_a, "rustsseclown").await;
    let peer = super_admin(&app, &fixture, tenant_a, "rustsseclpeer").await;
    let other_tenant = super_admin(&app, &fixture, tenant_b, "rustsseclotb").await;

    let mut own = SseClient::connect(addr, &owner.access, "close-1").await;
    assert!(own.read_until("connected", 3000).await, "{}", own.buffer);
    let mut kept = SseClient::connect(addr, &owner.access, "").await;
    assert!(kept.read_until("connected", 3000).await, "{}", kept.buffer);
    let connection_id = own.connection_id();
    assert_eq!(sse.count(), 2);

    // 缺参：Java `@RequestParam` 缺失，400
    let body = sse_close(&app, &owner, "").await;
    assert_eq!(
        (body["code"].as_i64(), body["msg"].as_str()),
        (Some(400), Some("请求参数缺失:connectionId")),
        "{body}"
    );
    // 未知连接：false
    let body = sse_close(&app, &owner, "?connectionId=sse:unknown").await;
    assert_eq!(ok(&body), &json!(false));
    // 同租户的其他用户、其它租户的用户：403，连接保留
    for intruder in [&peer, &other_tenant] {
        let body = sse_close(&app, intruder, &format!("?connectionId={connection_id}")).await;
        assert_eq!(body["code"], 403, "{body}");
    }
    assert_eq!(sse.count(), 2);
    assert!(!own.read_until("event: close", 300).await, "{}", own.buffer);

    // 本人：true，收到 CLIENT_CLOSE 后连接结束、移出连接表，另一条连接不受影响
    let body = sse_close(&app, &owner, &format!("?connectionId={connection_id}")).await;
    assert_eq!(ok(&body), &json!(true));
    let expected =
        r#"data: {"reason":"CLIENT_CLOSE","reconnect":false,"message":"客户端主动关闭"}"#;
    assert!(own.read_until(expected, 3000).await, "{}", own.buffer);
    assert!(own.buffer.contains("event: close"), "{}", own.buffer);
    assert!(
        own.read_until("\r\n0\r\n\r\n", 3000).await,
        "{}",
        own.buffer
    );
    assert_eq!(sse.count(), 1);
    let body = sse_close(&app, &owner, &format!("?connectionId={connection_id}")).await;
    assert_eq!(ok(&body), &json!(false));
    assert!(
        !kept.read_until("event: close", 300).await,
        "{}",
        kept.buffer
    );
    assert_eq!(sse.count(), 1);
    fixture.cleanup(&app.db).await;
}

/// 停机（`SseMessageSender::shutdown`，server 收到停机信号时调用）：活动连接收到 `close: SHUTDOWN`
/// （`reconnect=true`）后结束，之后的新连接 503、空响应体（Java `SseController#connect`）。
#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn sse_shutdown_rejects_new_connections() {
    let mut app = TestApp::new().await;
    let options = yudao_server::AppOptions {
        sse: SseConfig {
            enable: true,
            ..SseConfig::default()
        },
        ..yudao_server::AppOptions::default()
    };
    let addr = app.serve(options).await;
    let sse = app.sse.clone().unwrap();
    let fixture = Fixture::new("ssestop");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin = super_admin(&app, &fixture, tenant, "rustssestopit").await;

    let mut active = SseClient::connect(addr, &admin.access, "").await;
    assert!(
        active.read_until("connected", 3000).await,
        "{}",
        active.buffer
    );
    assert_eq!(sse.shutdown(), 1);
    let expected =
        r#"data: {"reason":"SHUTDOWN","reconnect":true,"message":"服务端停机，请重连其它节点"}"#;
    assert!(active.read_until(expected, 3000).await, "{}", active.buffer);
    assert!(
        active.read_until("\r\n0\r\n\r\n", 3000).await,
        "{}",
        active.buffer
    );
    let mut rejected = SseClient::connect(addr, &admin.access, "").await;
    assert!(
        rejected.read_until("content-length: 0", 3000).await,
        "{}",
        rejected.buffer
    );
    assert!(
        rejected
            .buffer
            .starts_with("HTTP/1.1 503 Service Unavailable"),
        "{}",
        rejected.buffer
    );
    assert_eq!(sse.count(), 0);
    fixture.cleanup(&app.db).await;
}

/// WebSocket 与 SSE 独立装配：WebSocket 关闭（`yudao.websocket.enable=false`）时 `/infra/ws` 不再升级，
/// `get-config` 报 `websocketEnabled=false`，公告的 WebSocket 推送静默成功；SSE 照常连接并收到推送。
#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn websocket_disabled_keeps_sse() {
    let mut app = TestApp::new().await;
    let options = yudao_server::AppOptions {
        websocket: WebSocketConfig {
            enable: false,
            ..WebSocketConfig::default()
        },
        sse: SseConfig {
            enable: true,
            ..SseConfig::default()
        },
        ..yudao_server::AppOptions::default()
    };
    let addr = app.serve(options).await;
    let fixture = Fixture::new("push-nows");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let admin = super_admin(&app, &fixture, tenant, "rustpushnows").await;

    // `/infra/ws` 没有路由，按已登录的未知地址返回 404（HTTP 200 的 JSON），不升级
    let error =
        tokio_tungstenite::connect_async(format!("ws://{addr}/infra/ws?token={}", admin.refresh))
            .await
            .expect_err("WebSocket 关闭时不应升级");
    let tokio_tungstenite::tungstenite::Error::Http(response) = error else {
        panic!("{error:?}");
    };
    assert_eq!(response.status(), 200);
    let body: Json = serde_json::from_slice(response.body().as_deref().unwrap()).unwrap();
    assert_eq!(
        (body["code"].as_i64(), body["msg"].as_str()),
        (Some(404), Some("请求地址不存在:infra/ws")),
        "{body}"
    );
    assert_eq!(app.websocket.as_ref().unwrap().count(), 0);

    let config = admin
        .send(&app, Method::GET, "/admin-api/infra/sse/get-config", None)
        .await;
    assert_eq!(
        ok(&config),
        &json!({
            "sseEnabled": true,
            "ssePath": "/infra/sse",
            "sseHeartbeatInterval": 25000,
            "sseRetryInterval": 5000,
            "websocketEnabled": false,
        })
    );

    let mut sse = SseClient::connect(addr, &admin.access, "nows").await;
    assert!(sse.read_until("connected", 3000).await, "{}", sse.buffer);
    let id = ok(&admin
        .send(
            &app,
            Method::POST,
            "/admin-api/system/notice/create",
            Some(json!({"title": "rust-it 无 WS", "type": 1, "content": "<p>x</p>", "status": 0})),
        )
        .await)
    .clone();
    let id = id
        .as_i64()
        .unwrap_or_else(|| id.as_str().unwrap().parse().unwrap());
    for transport in ["WEBSOCKET", "SSE"] {
        let body = admin
            .send(
                &app,
                Method::POST,
                &format!("/admin-api/system/notice/push?id={id}&transport={transport}"),
                None,
            )
            .await;
        assert_eq!(ok(&body), &json!(true));
    }
    assert!(
        sse.read_until("event: notice-push", 3000).await,
        "{}",
        sse.buffer
    );
    let event_id = ok(&admin
        .send(
            &app,
            Method::POST,
            "/admin-api/infra/sse/send-demo",
            Some(json!({"text": "无 WS 的 SSE"})),
        )
        .await)
    .as_str()
    .unwrap()
    .to_owned();
    assert!(
        sse.read_until(&format!("id: {event_id}"), 3000).await,
        "{}",
        sse.buffer
    );
    fixture.cleanup(&app.db).await;
}

/// 实际握手并发送非法帧，不依赖数据库。
#[tokio::test]
async fn websocket_protocol_boundaries() {
    use tokio_tungstenite::tungstenite::{
        Error,
        protocol::frame::{
            Frame,
            coding::{Data, OpCode},
        },
    };
    use yudao_framework::{security::LoginUser, websocket::WebSocketMessageSender};
    let sender = WebSocketMessageSender::new(WebSocketConfig::default(), vec![]);
    let user = LoginUser {
        id: 1,
        user_type: 2,
        tenant_id: 1,
        scopes: vec![],
        expires_time: yudao_framework::common::util::time::now() + Duration::from_secs(60),
        info: vec![],
        visit_tenant_id: None,
    };
    let app = sender
        .router()
        .nest("/auth", sender.router().layer(axum::Extension(user)));
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    let anonymous = tokio_tungstenite::connect_async(format!("ws://{addr}/infra/ws")).await;
    assert!(
        matches!(anonymous,Err(Error::Http(response)) if response.status()==200 && !response.headers().contains_key("content-type"))
    );
    for (message, code) in [
        (Message::Binary(vec![1].into()), 1003),
        (
            Message::Frame(Frame::message(vec![0xff], OpCode::Data(Data::Text), true)),
            1007,
        ),
        (Message::Text("😀".repeat(4097).into()), 1009),
    ] {
        let (mut ws, _) = tokio_tungstenite::connect_async(format!("ws://{addr}/auth/infra/ws"))
            .await
            .unwrap();
        ws.send(message).await.unwrap();
        let frame = ws_next(&mut ws, 3000).await;
        assert!(
            matches!(&frame,Some(Message::Close(Some(close))) if u16::from(close.code)==code),
            "{code}: {frame:?}"
        );
    }
    server.abort();
}
