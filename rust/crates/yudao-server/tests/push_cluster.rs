//! 多实例推送：两个实例共用 Redis，WebSocket 与 SSE 都用 Redis 发送器（Java `sender-type: redis`）。
//!
//! 覆盖：实例 A 发起的公告推送、演示消息到达实例 B 的连接；租户隔离；发布到总线的报文与 Java
//! `RedisWebSocketMessage`/`RedisSseMessage` 一致；按 Java 报文注入的消息（空租户回退租户头、
//! 系统级广播、指定会话、非法报文）按 Java 规则投递；订阅连接被 Redis 断开后自动恢复。
//! 另测两种协议各自选择发送器：WebSocket `local`、SSE `redis` 时只有 SSE 跨实例。
//!
//! 需要 cargo 特性 `ws-redis`：`cargo test -p yudao-server --features ws-redis --test push_cluster`。
#![cfg(feature = "ws-redis")]

mod common;

use std::time::Duration;

use axum::http::Method;
use common::{Fixture, REDIS_URL_ENV, TestApp};
use futures_util::{SinkExt, StreamExt};
use serde_json::{Value as Json, json};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio_tungstenite::tungstenite::Message;
use yudao_framework::sse::SseConfig;
use yudao_framework::websocket::{SenderBrokers, SenderType, WebSocketConfig};

struct Session {
    tenant: String,
    access: String,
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

/// 建超级管理员并登录，返回会话与用户编号。
async fn super_admin(
    app: &TestApp,
    fixture: &Fixture,
    tenant: i64,
    username: &str,
) -> (Session, i64) {
    let user = fixture.user(&app.db, tenant, username, "pass1234", 0).await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, user, role).await;
    let tenant_header = tenant.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant_header.as_str())],
            &json!({"username": username, "password": "pass1234"}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    let access = body["data"]["accessToken"].as_str().unwrap().to_owned();
    let session = Session {
        tenant: tenant_header,
        auth: format!("Bearer {access}"),
        access,
    };
    (session, user)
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

/// 读下一条文本帧，超时返回 `None`。
async fn ws_text(ws: &mut Ws, millis: u64) -> Option<String> {
    let deadline = tokio::time::Instant::now() + Duration::from_millis(millis);
    loop {
        let remaining = deadline.checked_duration_since(tokio::time::Instant::now())?;
        match tokio::time::timeout(remaining, ws.next()).await {
            Ok(Some(Ok(Message::Text(text)))) => return Some(text.to_string()),
            Ok(Some(Ok(_))) => continue,
            _ => return None,
        }
    }
}

fn frame(text: &str) -> (String, Json) {
    let frame: Json = serde_json::from_str(text).unwrap();
    let content = frame["content"].as_str().unwrap();
    (
        frame["type"].as_str().unwrap().to_owned(),
        serde_json::from_str(content).unwrap(),
    )
}

struct SseClient {
    stream: tokio::net::TcpStream,
    buffer: String,
}

impl SseClient {
    async fn connect(addr: std::net::SocketAddr, token: &str) -> Self {
        let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
        let request = format!(
            "GET /infra/sse/connect?token={token} HTTP/1.1\r\nHost: {addr}\r\nAccept: text/event-stream\r\n\r\n"
        );
        stream.write_all(request.as_bytes()).await.unwrap();
        let mut client = Self {
            stream,
            buffer: String::new(),
        };
        assert!(
            client.read_until("connected", 3000).await,
            "{}",
            client.buffer
        );
        client
    }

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

fn redis_url() -> String {
    std::env::var(REDIS_URL_ENV).unwrap()
}

/// 两个用例共用 Redis 频道并用旁听连接核对报文，串行执行，避免读到对方的消息。
static SERIAL: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

async fn instance(
    app: &mut TestApp,
    websocket: SenderType,
    sse: SenderType,
) -> std::net::SocketAddr {
    let options = yudao_server::AppOptions {
        websocket: WebSocketConfig {
            sender: websocket,
            ..WebSocketConfig::default()
        },
        sse: SseConfig {
            enable: true,
            sender: sse,
            ..SseConfig::default()
        },
        ..common::options()
    };
    let addr = app.serve(options).await;
    let brokers = SenderBrokers {
        redis_url: Some(redis_url()),
        ..SenderBrokers::default()
    };
    app.websocket
        .as_ref()
        .unwrap()
        .start(&brokers)
        .await
        .unwrap();
    app.sse.as_ref().unwrap().start(&brokers).await.unwrap();
    addr
}

/// 直接向 Redis 频道发布（模拟 Java 实例的 `RedisMQTemplate#send`）。
async fn publish(channel: &str, payload: &str) {
    let client = redis::Client::open(redis_url()).unwrap();
    let mut connection = client.get_multiplexed_async_connection().await.unwrap();
    let receivers: i64 = redis::cmd("PUBLISH")
        .arg(channel)
        .arg(payload)
        .query_async(&mut connection)
        .await
        .unwrap();
    // 两个实例各订阅一次，外加用例自己的旁听连接
    assert!(receivers >= 2, "{channel} 订阅数 {receivers}");
}

/// 读旁听连接上的下一条消息。
async fn next_published(
    stream: &mut (impl futures_util::Stream<Item = redis::Msg> + Unpin),
) -> (String, Json) {
    let message = tokio::time::timeout(Duration::from_secs(3), stream.next())
        .await
        .expect("3 秒内未收到总线消息")
        .unwrap();
    let payload: String = message.get_payload().unwrap();
    (
        message.get_channel_name().to_owned(),
        serde_json::from_str(&payload).unwrap(),
    )
}

/// 跳过旁听连接上的若干条消息（不解析，含故意发布的非法报文）。
async fn skip_published(
    stream: &mut (impl futures_util::Stream<Item = redis::Msg> + Unpin),
    count: usize,
) {
    for _ in 0..count {
        tokio::time::timeout(Duration::from_secs(3), stream.next())
            .await
            .expect("3 秒内未收到总线消息")
            .unwrap();
    }
}

fn assert_java_shape(channel: &str, body: &Json, tenant: i64, message_type: &str) {
    let (message, target_key) = match channel {
        "RedisWebSocketMessage" => (body, "sessionId"),
        "RedisSseMessage" => (&body["message"], "connectionId"),
        other => panic!("未知频道 {other}"),
    };
    assert_eq!(
        body["headers"],
        json!({"tenant-id": tenant.to_string()}),
        "{body}"
    );
    let keys: Vec<&str> = message
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .filter(|key| *key != "headers")
        .collect();
    let mut expected = vec![
        target_key,
        "userType",
        "userId",
        "messageType",
        "messageContent",
        "eventId",
        "tenantId",
        "timestamp",
    ];
    expected.sort_unstable();
    let mut keys = keys;
    keys.sort_unstable();
    assert_eq!(keys, expected, "{body}");
    assert_eq!(message[target_key], Json::Null);
    assert_eq!(message["userType"], 2);
    assert_eq!(message["tenantId"], tenant);
    assert_eq!(message["messageType"], message_type);
    let event_id = message["eventId"].as_str().unwrap();
    assert!(
        event_id.len() == 32 && event_id.bytes().all(|b| b.is_ascii_hexdigit()),
        "{event_id}"
    );
    assert!(message["timestamp"].as_i64().unwrap() > 1_700_000_000_000);
}

#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn redis_sender_spans_instances() {
    let _serial = SERIAL.lock().await;
    let mut app_a = TestApp::new().await;
    let mut app_b = TestApp::new().await;
    // 旁听连接先订阅，记录实例发布的原始报文
    let listener = redis::Client::open(redis_url()).unwrap();
    let mut tap = listener.get_async_pubsub().await.unwrap();
    tap.subscribe(&["RedisWebSocketMessage", "RedisSseMessage"])
        .await
        .unwrap();
    let mut tap = tap.into_on_message();

    let addr_a = instance(&mut app_a, SenderType::Redis, SenderType::Redis).await;
    let addr_b = instance(&mut app_b, SenderType::Redis, SenderType::Redis).await;
    let fixture = Fixture::new("pcl");
    fixture.cleanup(&app_a.db).await;
    let tenant_a = fixture
        .tenant(&app_a.db, "a", 0, "2099-01-01 00:00:00")
        .await;
    let tenant_b = fixture
        .tenant(&app_a.db, "b", 0, "2099-01-01 00:00:00")
        .await;
    let (admin_a, admin_a_id) = super_admin(&app_a, &fixture, tenant_a, "rustclusadma").await;
    let (peer_a, _) = super_admin(&app_a, &fixture, tenant_a, "rustclusadmp").await;
    let (admin_b, _) = super_admin(&app_a, &fixture, tenant_b, "rustclusadmb").await;

    // 租户 a 的管理员连在实例 B，租户 b 的管理员连在实例 A
    let mut ws_on_b = ws_connect(addr_b, &admin_a.access).await;
    let mut sse_on_b = SseClient::connect(addr_b, &admin_a.access).await;
    let mut other_tenant_on_a = ws_connect(addr_a, &admin_b.access).await;
    let mut peer_on_a = ws_connect(addr_a, &peer_a.access).await;
    // 等待两个实例登记连接
    for _ in 0..50 {
        let ws_a = app_a.websocket.as_ref().unwrap();
        let ws_b = app_b.websocket.as_ref().unwrap();
        let sse_b = app_b.sse.as_ref().unwrap();
        if ws_a.count() == 2 && ws_b.count() == 1 && sse_b.count() == 1 {
            break;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }

    // 1. 实例 A 推送公告：WebSocket 与 SSE 都到达实例 B 的连接，报文与 Java 一致，其它租户收不到
    let id = ok(&admin_a
        .send(
            &app_a,
            Method::POST,
            "/admin-api/system/notice/create",
            Some(json!({"title": "rust-it 集群", "type": 1, "content": "<p>x</p>", "status": 0})),
        )
        .await)
    .clone();
    let id = id
        .as_i64()
        .unwrap_or_else(|| id.as_str().unwrap().parse().unwrap());
    let body = admin_a
        .send(
            &app_a,
            Method::POST,
            &format!("/admin-api/system/notice/push?id={id}&transport=WEBSOCKET"),
            None,
        )
        .await;
    assert_eq!(ok(&body), &json!(true));
    let text = ws_text(&mut ws_on_b, 3000)
        .await
        .expect("实例 B 未收到公告");
    let (message_type, content) = frame(&text);
    assert_eq!(message_type, "notice-push");
    assert_eq!(content["title"], "rust-it 集群");
    let text = ws_text(&mut peer_on_a, 3000)
        .await
        .expect("实例 A 同租户未收到");
    assert_eq!(frame(&text).0, "notice-push");
    let (channel, published) = next_published(&mut tap).await;
    assert_eq!(channel, "RedisWebSocketMessage");
    assert_java_shape(&channel, &published, tenant_a, "notice-push");

    let body = admin_a
        .send(
            &app_a,
            Method::POST,
            &format!("/admin-api/system/notice/push?id={id}&transport=SSE"),
            None,
        )
        .await;
    assert_eq!(ok(&body), &json!(true));
    assert!(
        sse_on_b.read_until("event: notice-push", 3000).await,
        "{}",
        sse_on_b.buffer
    );
    let (channel, published) = next_published(&mut tap).await;
    assert_eq!(channel, "RedisSseMessage");
    assert_java_shape(&channel, &published, tenant_a, "notice-push");
    let event_id = published["message"]["eventId"].as_str().unwrap().to_owned();
    assert!(
        sse_on_b.buffer.contains(&format!("id: {event_id}")),
        "{}",
        sse_on_b.buffer
    );
    assert!(
        ws_text(&mut other_tenant_on_a, 500).await.is_none(),
        "租户 b 不应收到"
    );

    // 2. 实例 A 上的演示监听器单发给实例 B 上的用户；SSE 演示接口经实例 B 发出，返回事件编号
    peer_on_a
        .send(Message::Text(
            json!({
                "type": "demo-message-send",
                "content": json!({"text": "跨实例", "toUserId": admin_a_id}).to_string(),
            })
            .to_string()
            .into(),
        ))
        .await
        .unwrap();
    let text = ws_text(&mut ws_on_b, 3000)
        .await
        .expect("实例 B 未收到演示消息");
    let (message_type, content) = frame(&text);
    assert_eq!(message_type, "demo-message-receive");
    assert_eq!(content["text"], "跨实例");
    assert_eq!(content["single"], true);
    assert!(
        ws_text(&mut peer_on_a, 500).await.is_none(),
        "单发不应回给发送者"
    );
    let _ = next_published(&mut tap).await;
    let body = admin_a
        .send(
            &app_b,
            Method::POST,
            "/admin-api/infra/sse/send-demo",
            Some(json!({"text": "sse 跨实例", "toUserId": admin_a_id})),
        )
        .await;
    let demo_event = ok(&body).as_str().unwrap().to_owned();
    assert!(
        sse_on_b
            .read_until(&format!("id: {demo_event}"), 3000)
            .await,
        "{}",
        sse_on_b.buffer
    );
    let _ = next_published(&mut tap).await;

    // 3. Java 报文注入：消息体无租户时取 headers 的 tenant-id
    let java_ws = |tenant: Json, headers: Json, session: Json, text: &str| {
        json!({
            "headers": headers,
            "sessionId": session,
            "userType": 2,
            "userId": null,
            "messageType": "java-push",
            "messageContent": json!({"text": text}).to_string(),
            "eventId": "0123456789abcdef0123456789abcdef",
            "tenantId": tenant,
            "timestamp": 1_700_000_000_000_i64,
        })
        .to_string()
    };
    publish(
        "RedisWebSocketMessage",
        &java_ws(
            Json::Null,
            json!({"tenant-id": tenant_a.to_string()}),
            Json::Null,
            "header",
        ),
    )
    .await;
    for ws in [&mut ws_on_b, &mut peer_on_a] {
        let text = ws_text(ws, 3000).await.expect("租户头回退未投递");
        assert_eq!(frame(&text).1["text"], "header");
    }
    assert!(ws_text(&mut other_tenant_on_a, 500).await.is_none());
    // 空租户且无租户头：系统级广播，两个租户都收到
    publish(
        "RedisWebSocketMessage",
        &java_ws(Json::Null, json!({}), Json::Null, "all"),
    )
    .await;
    for ws in [&mut ws_on_b, &mut other_tenant_on_a, &mut peer_on_a] {
        let text = ws_text(ws, 3000).await.expect("系统级广播未投递");
        assert_eq!(frame(&text).1["text"], "all");
    }
    // 指定 Tomcat 风格的会话编号：本实例没有这样的会话，不投递
    publish(
        "RedisWebSocketMessage",
        &java_ws(json!(tenant_a), json!({}), json!("1"), "session"),
    )
    .await;
    // 非法报文只记日志，订阅不受影响
    publish("RedisWebSocketMessage", "not json").await;
    publish(
        "RedisWebSocketMessage",
        &java_ws(json!(tenant_a), json!({}), Json::Null, "after-bad"),
    )
    .await;
    for ws in [&mut ws_on_b, &mut peer_on_a] {
        let text = ws_text(ws, 3000).await.expect("非法报文后未恢复");
        assert_eq!(frame(&text).1["text"], "after-bad");
    }
    assert!(ws_text(&mut other_tenant_on_a, 300).await.is_none());
    skip_published(&mut tap, 5).await;

    // 4. Java SSE 报文：指定连接编号只投该连接
    let connection_id = sse_on_b.connection_id();
    let java_sse = json!({
        "headers": {"tenant-id": tenant_a.to_string()},
        "message": {
            "connectionId": connection_id,
            "userType": null,
            "userId": null,
            "messageType": "java-sse",
            "messageContent": "{\"text\":\"conn\"}",
            "eventId": "fedcba9876543210fedcba9876543210",
            "tenantId": tenant_a,
            "timestamp": 1_700_000_000_000_i64,
        },
    })
    .to_string();
    publish("RedisSseMessage", &java_sse).await;
    assert!(
        sse_on_b
            .read_until("id: fedcba9876543210fedcba9876543210", 3000)
            .await,
        "{}",
        sse_on_b.buffer
    );
    assert!(
        sse_on_b.buffer.contains("event: java-sse"),
        "{}",
        sse_on_b.buffer
    );
    let _ = next_published(&mut tap).await;

    // 5. Redis 断开全部订阅连接（含旁听连接）后，实例自动重新订阅
    let mut admin = redis::Client::open(redis_url())
        .unwrap()
        .get_multiplexed_async_connection()
        .await
        .unwrap();
    let killed: i64 = redis::cmd("CLIENT")
        .arg("KILL")
        .arg("TYPE")
        .arg("pubsub")
        .query_async(&mut admin)
        .await
        .unwrap();
    assert!(killed >= 4, "断开的订阅连接 {killed}");
    let mut delivered = false;
    for _ in 0..30 {
        tokio::time::sleep(Duration::from_millis(200)).await;
        let receivers: i64 = redis::cmd("PUBLISH")
            .arg("RedisWebSocketMessage")
            .arg(java_ws(json!(tenant_a), json!({}), Json::Null, "probe"))
            .query_async(&mut admin)
            .await
            .unwrap();
        if receivers >= 2 {
            delivered = true;
            break;
        }
    }
    assert!(delivered, "订阅未恢复");
    let body = admin_a
        .send(
            &app_a,
            Method::POST,
            &format!("/admin-api/system/notice/push?id={id}&transport=WEBSOCKET"),
            None,
        )
        .await;
    assert_eq!(ok(&body), &json!(true));
    let mut recovered = false;
    for _ in 0..10 {
        match ws_text(&mut ws_on_b, 3000).await {
            Some(text) if frame(&text).0 == "notice-push" => {
                recovered = true;
                break;
            }
            Some(_) => continue,
            None => break,
        }
    }
    assert!(recovered, "重新订阅后实例 B 未收到公告");

    let _ = ws_on_b.close(None).await;
    let _ = other_tenant_on_a.close(None).await;
    let _ = peer_on_a.close(None).await;
    fixture.cleanup(&app_a.db).await;
}

/// WebSocket 与 SSE 各自选择发送器（Java `yudao.websocket.sender-type`、`yudao.sse.sender-type`
/// 互不影响）：WebSocket `local` 只投递本实例、不发布到总线；同时 SSE `redis` 真实跨实例。
#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn websocket_local_with_sse_redis() {
    let _serial = SERIAL.lock().await;
    let mut app_a = TestApp::new().await;
    let mut app_b = TestApp::new().await;
    let listener = redis::Client::open(redis_url()).unwrap();
    let mut tap = listener.get_async_pubsub().await.unwrap();
    tap.subscribe(&["RedisWebSocketMessage", "RedisSseMessage"])
        .await
        .unwrap();
    let mut tap = tap.into_on_message();

    let addr_a = instance(&mut app_a, SenderType::Local, SenderType::Redis).await;
    let addr_b = instance(&mut app_b, SenderType::Local, SenderType::Redis).await;
    let fixture = Fixture::new("pmx");
    fixture.cleanup(&app_a.db).await;
    let tenant = fixture
        .tenant(&app_a.db, "a", 0, "2099-01-01 00:00:00")
        .await;
    let (admin, admin_id) = super_admin(&app_a, &fixture, tenant, "rustmixadm").await;

    let mut ws_on_a = ws_connect(addr_a, &admin.access).await;
    let mut ws_on_b = ws_connect(addr_b, &admin.access).await;
    let mut sse_on_b = SseClient::connect(addr_b, &admin.access).await;
    for _ in 0..50 {
        let ws_a = app_a.websocket.as_ref().unwrap();
        let ws_b = app_b.websocket.as_ref().unwrap();
        if ws_a.count() == 1 && ws_b.count() == 1 {
            break;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    assert_eq!(app_b.sse.as_ref().unwrap().count(), 1);

    let id = ok(&admin
        .send(
            &app_a,
            Method::POST,
            "/admin-api/system/notice/create",
            Some(json!({"title": "rust-it 混合", "type": 1, "content": "<p>x</p>", "status": 0})),
        )
        .await)
    .clone();
    let id = id
        .as_i64()
        .unwrap_or_else(|| id.as_str().unwrap().parse().unwrap());

    // 1. WebSocket local：实例 A 发起只到实例 A 的连接，实例 B 收不到，总线上没有报文
    let body = admin
        .send(
            &app_a,
            Method::POST,
            &format!("/admin-api/system/notice/push?id={id}&transport=WEBSOCKET"),
            None,
        )
        .await;
    assert_eq!(ok(&body), &json!(true));
    let text = ws_text(&mut ws_on_a, 3000)
        .await
        .expect("实例 A 未收到公告");
    assert_eq!(frame(&text).0, "notice-push");
    assert!(
        ws_text(&mut ws_on_b, 500).await.is_none(),
        "WebSocket local 不应跨实例"
    );
    assert!(
        tokio::time::timeout(Duration::from_millis(500), tap.next())
            .await
            .is_err(),
        "WebSocket local 不应发布到 Redis"
    );

    // 2. SSE redis：实例 A 发起的公告与演示消息到达实例 B 的 SSE 连接，报文与 Java 一致
    let body = admin
        .send(
            &app_a,
            Method::POST,
            &format!("/admin-api/system/notice/push?id={id}&transport=SSE"),
            None,
        )
        .await;
    assert_eq!(ok(&body), &json!(true));
    assert!(
        sse_on_b.read_until("event: notice-push", 3000).await,
        "{}",
        sse_on_b.buffer
    );
    let (channel, published) = next_published(&mut tap).await;
    assert_eq!(channel, "RedisSseMessage");
    assert_java_shape(&channel, &published, tenant, "notice-push");
    let body = admin
        .send(
            &app_a,
            Method::POST,
            "/admin-api/infra/sse/send-demo",
            Some(json!({"text": "混合跨实例", "toUserId": admin_id})),
        )
        .await;
    let demo_event = ok(&body).as_str().unwrap().to_owned();
    assert!(
        sse_on_b
            .read_until(&format!("id: {demo_event}"), 3000)
            .await,
        "{}",
        sse_on_b.buffer
    );
    let (channel, _) = next_published(&mut tap).await;
    assert_eq!(channel, "RedisSseMessage");

    let _ = ws_on_a.close(None).await;
    let _ = ws_on_b.close(None).await;
    fixture.cleanup(&app_a.db).await;
}
