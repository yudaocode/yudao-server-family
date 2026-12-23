//! 批次 C：通知公告、站内信、定时任务、Redis 监控、WebSocket / SSE 推送的真实 MySQL + Redis 集成测试。
//!
//! 推送相关用例在随机端口上真实监听，用 WebSocket 客户端与原始 TCP（SSE）连接；定时任务用例
//! 等待调度器真实执行并核对 `infra_job_log`。

mod common;

use std::time::Duration;

use axum::http::Method;
use common::{Fixture, TestApp, execute, get_int, query};
use futures_util::{SinkExt, StreamExt};
use sea_orm::DatabaseConnection;
use serde_json::{Value as Json, json};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio_tungstenite::tungstenite::Message;
use yudao_framework::sse::SseConfig;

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

    async fn get(&self, app: &TestApp, uri: &str) -> Json {
        app.get(uri, &self.headers()).await
    }

    async fn send(&self, app: &TestApp, method: Method, uri: &str, body: Option<Json>) -> Json {
        app.send(method, uri, &self.headers(), body.as_ref()).await
    }
}

async fn login(app: &TestApp, tenant_id: i64, username: &str, password: &str) -> Session {
    let tenant = tenant_id.to_string();
    let body = app
        .post_json(
            "/admin-api/system/auth/login",
            &[("tenant-id", tenant.as_str())],
            &json!({"username": username, "password": password}),
        )
        .await;
    assert_eq!(body["code"], 0, "登录失败: {body}");
    let access = body["data"]["accessToken"].as_str().unwrap().to_owned();
    let refresh = body["data"]["refreshToken"].as_str().unwrap().to_owned();
    Session {
        tenant,
        auth: format!("Bearer {access}"),
        access,
        refresh,
    }
}

/// 租户内的超级管理员（角色编码 `super_admin`），返回会话与用户编号。
async fn super_admin(
    app: &TestApp,
    fixture: &Fixture,
    tenant: i64,
    username: &str,
) -> (Session, i64) {
    let user = fixture.user(&app.db, tenant, username, "pass1234", 0).await;
    let role = fixture.role(&app.db, tenant, "super_admin", 0).await;
    fixture.user_role(&app.db, tenant, user, role).await;
    (login(app, tenant, username, "pass1234").await, user)
}

fn ok(body: &Json) -> &Json {
    assert_eq!(body["code"], 0, "{body}");
    &body["data"]
}

fn as_id(value: &Json) -> i64 {
    value
        .as_i64()
        .or_else(|| value.as_str().and_then(|value| value.parse().ok()))
        .unwrap_or_else(|| panic!("不是编号: {value}"))
}

fn id_of(body: &Json) -> i64 {
    as_id(ok(body))
}

fn error(body: &Json) -> (i64, String) {
    (
        body["code"].as_i64().unwrap(),
        body["msg"].as_str().unwrap_or_default().to_owned(),
    )
}

async fn count(db: &DatabaseConnection, sql: &str, values: Vec<sea_orm::Value>) -> i64 {
    query(db, sql, values).await[0]
        .try_get_by_index::<i64>(0)
        .unwrap()
}

/// 轮询直到条件成立，最多 `seconds` 秒。
async fn wait_until<F, Fut>(seconds: u64, mut check: F) -> bool
where
    F: FnMut() -> Fut,
    Fut: std::future::Future<Output = bool>,
{
    let deadline = tokio::time::Instant::now() + Duration::from_secs(seconds);
    while tokio::time::Instant::now() < deadline {
        if check().await {
            return true;
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    false
}

type Ws =
    tokio_tungstenite::WebSocketStream<tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>>;

async fn ws_connect(addr: std::net::SocketAddr, token: &str) -> Ws {
    let (ws, _) = tokio_tungstenite::connect_async(format!("ws://{addr}/infra/ws?token={token}"))
        .await
        .unwrap();
    ws
}

/// 读下一条文本帧（跳过控制帧），超时返回 `None`。
async fn ws_next(ws: &mut Ws, millis: u64) -> Option<String> {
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

/// 原始 TCP 上的 SSE 连接：读到包含 `needle` 的内容为止，返回目前读到的全部文本。
struct SseClient {
    stream: tokio::net::TcpStream,
    buffer: String,
}

impl SseClient {
    async fn connect(addr: std::net::SocketAddr, session: &Session) -> Self {
        let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
        let request = format!(
            "GET /infra/sse/connect?clientId=rust-it HTTP/1.1\r\nHost: {addr}\r\nAccept: text/event-stream\r\ntenant-id: {}\r\nAuthorization: Bearer {}\r\n\r\n",
            session.tenant, session.access
        );
        stream.write_all(request.as_bytes()).await.unwrap();
        Self {
            stream,
            buffer: String::new(),
        }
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
}

// ========== 通知公告与推送 ==========

#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn notice_crud_isolation_and_push() {
    let mut app = TestApp::new().await;
    let options = yudao_server::AppOptions {
        sse: SseConfig {
            enable: true,
            ..SseConfig::default()
        },
        ..yudao_server::AppOptions::default()
    };
    let addr = app.serve(options).await;
    let fixture = Fixture::new("c-notice");
    fixture.cleanup(&app.db).await;
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let (admin_a, user_a) = super_admin(&app, &fixture, tenant_a, "rustcnoticea").await;
    let (admin_b, _) = super_admin(&app, &fixture, tenant_b, "rustcnoticeb").await;

    // 校验文案
    let body = admin_a
        .send(
            &app,
            Method::POST,
            "/admin-api/system/notice/create",
            Some(json!({"title": "", "type": 1})),
        )
        .await;
    assert_eq!(
        error(&body),
        (400, "请求参数不正确:公告标题不能为空".into())
    );
    let long = "长".repeat(51);
    let body = admin_a
        .send(
            &app,
            Method::POST,
            "/admin-api/system/notice/create",
            Some(json!({"title": long, "type": 1})),
        )
        .await;
    assert_eq!(
        error(&body),
        (400, "请求参数不正确:公告标题不能超过50个字符".into())
    );

    // 增改查与租户隔离
    let id = id_of(
        &admin_a
            .send(&app, Method::POST, "/admin-api/system/notice/create", Some(json!({"title": "rust-it 公告", "type": 1, "content": "<p>hi</p>", "status": 0})))
            .await,
    );
    let body = admin_a
        .send(
            &app,
            Method::PUT,
            "/admin-api/system/notice/update",
            Some(json!({"id": id, "title": "rust-it 公告2", "type": 1})),
        )
        .await;
    ok(&body);
    let got = admin_a
        .get(&app, &format!("/admin-api/system/notice/get?id={id}"))
        .await;
    assert_eq!(ok(&got)["title"], "rust-it 公告2");
    assert_eq!(ok(&got)["content"], "<p>hi</p>", "未传的字段不更新");
    let page = admin_a
        .get(
            &app,
            "/admin-api/system/notice/page?pageNo=1&pageSize=10&title=rust-it",
        )
        .await;
    assert_eq!(ok(&page)["total"], 1);
    let page = admin_b
        .get(&app, "/admin-api/system/notice/page?pageNo=1&pageSize=10")
        .await;
    assert_eq!(ok(&page)["total"], 0, "租户 B 看不到租户 A 的公告");
    let got = admin_b
        .get(&app, &format!("/admin-api/system/notice/get?id={id}"))
        .await;
    assert!(ok(&got).is_null());
    let body = admin_b
        .send(
            &app,
            Method::POST,
            &format!("/admin-api/system/notice/push?id={id}"),
            None,
        )
        .await;
    assert_eq!(body["code"], 500, "租户 B 推送不到租户 A 的公告: {body}");

    // 未登录不能建立 WebSocket
    assert!(
        tokio_tungstenite::connect_async(format!("ws://{addr}/infra/ws?token=bad"))
            .await
            .is_err()
    );
    // WebSocket：前端用刷新令牌连接
    let mut ws_a = ws_connect(addr, &admin_a.refresh).await;
    let mut ws_b = ws_connect(addr, &admin_b.refresh).await;
    ws_a.send(Message::Text("ping".into())).await.unwrap();
    assert_eq!(ws_next(&mut ws_a, 2000).await.as_deref(), Some("pong"));

    let body = admin_a
        .send(
            &app,
            Method::POST,
            &format!("/admin-api/system/notice/push?id={id}"),
            None,
        )
        .await;
    ok(&body);
    let frame: Json =
        serde_json::from_str(&ws_next(&mut ws_a, 3000).await.expect("租户 A 收到公告")).unwrap();
    assert_eq!(frame["type"], "notice-push");
    let content: Json = serde_json::from_str(frame["content"].as_str().unwrap()).unwrap();
    assert_eq!(content["title"], "rust-it 公告2");
    assert_eq!(as_id(&content["id"]), id);
    assert!(
        ws_next(&mut ws_b, 500).await.is_none(),
        "租户 B 收不到租户 A 的公告"
    );

    // 演示监听器：群发给同租户管理员
    let send =
        json!({"type": "demo-message-send", "content": json!({"text": "hello"}).to_string()});
    ws_a.send(Message::Text(send.to_string().into()))
        .await
        .unwrap();
    let frame: Json =
        serde_json::from_str(&ws_next(&mut ws_a, 3000).await.expect("收到演示回包")).unwrap();
    assert_eq!(frame["type"], "demo-message-receive");
    let content: Json = serde_json::from_str(frame["content"].as_str().unwrap()).unwrap();
    assert_eq!(
        content,
        json!({"fromUserId": user_a, "text": "hello", "single": false})
    );
    assert!(ws_next(&mut ws_b, 500).await.is_none());

    // SSE：首个事件为 connected，之后收到推送
    let mut sse = SseClient::connect(addr, &admin_a).await;
    assert!(
        sse.read_until("connected", 3000).await,
        "SSE 首帧: {}",
        sse.buffer
    );
    assert!(sse.buffer.starts_with("HTTP/1.1 200"), "{}", sse.buffer);
    assert!(
        sse.buffer
            .to_ascii_lowercase()
            .contains("content-type: text/event-stream"),
        "{}",
        sse.buffer
    );
    let body = admin_a
        .send(
            &app,
            Method::POST,
            &format!("/admin-api/system/notice/push?id={id}&transport=SSE"),
            None,
        )
        .await;
    ok(&body);
    assert!(
        sse.read_until("notice-push", 3000).await,
        "SSE 推送: {}",
        sse.buffer
    );
    assert!(sse.buffer.contains("rust-it 公告2"));
    let body = admin_a
        .send(
            &app,
            Method::POST,
            &format!("/admin-api/system/notice/push?id={id}&transport=MQ"),
            None,
        )
        .await;
    assert_eq!(
        error(&body),
        (400, "推送方式必须是 WEBSOCKET 或 SSE".into())
    );

    // 删除
    ok(&admin_a
        .send(
            &app,
            Method::DELETE,
            &format!("/admin-api/system/notice/delete?id={id}"),
            None,
        )
        .await);
    let body = admin_a
        .send(
            &app,
            Method::DELETE,
            &format!("/admin-api/system/notice/delete?id={id}"),
            None,
        )
        .await;
    assert_eq!(error(&body), (1_002_008_001, "当前通知公告不存在".into()));

    fixture.cleanup(&app.db).await;
}

// ========== 站内信 ==========

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn notify_template_send_and_messages() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("c-notify");
    fixture.cleanup(&app.db).await;
    execute(
        &app.db,
        "DELETE FROM system_notify_template WHERE code LIKE 'rust-it-%'",
        vec![],
    )
    .await;
    let tenant_a = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let tenant_b = fixture.tenant(&app.db, "b", 0, "2099-01-01 00:00:00").await;
    let (admin_a, user_a) = super_admin(&app, &fixture, tenant_a, "rustcnotifya").await;
    let (admin_b, _) = super_admin(&app, &fixture, tenant_b, "rustcnotifyb").await;

    // 模板校验与参数解析
    let body = admin_a
        .send(&app, Method::POST, "/admin-api/system/notify-template/create", Some(json!({"name": "", "code": "rust-it-a", "type": 1, "nickname": "n", "content": "c", "status": 0})))
        .await;
    assert_eq!(
        error(&body),
        (400, "请求参数不正确:模版名称不能为空".into())
    );
    let body = admin_a
        .send(&app, Method::POST, "/admin-api/system/notify-template/create", Some(json!({"name": "t", "code": "rust-it-a", "type": 1, "nickname": "n", "content": "c", "status": 5})))
        .await;
    assert_eq!(
        error(&body),
        (400, "请求参数不正确:状态必须是 [0, 1]".into())
    );
    let template = json!({"name": "rust-it 模板", "code": "rust-it-a", "type": 1, "nickname": "系统", "content": "你好 {name}，你有 {n} 条待办", "status": 0});
    let template_id = id_of(
        &admin_a
            .send(
                &app,
                Method::POST,
                "/admin-api/system/notify-template/create",
                Some(template.clone()),
            )
            .await,
    );
    let body = admin_a
        .send(
            &app,
            Method::POST,
            "/admin-api/system/notify-template/create",
            Some(template),
        )
        .await;
    assert_eq!(
        error(&body),
        (
            1_002_026_001,
            "已经存在编码为【rust-it-a】的站内信模板".into()
        )
    );
    let got = admin_a
        .get(
            &app,
            &format!("/admin-api/system/notify-template/get?id={template_id}"),
        )
        .await;
    assert_eq!(ok(&got)["params"], json!(["name", "n"]));
    // 模板忽略租户：租户 B 也能看到
    let page = admin_b
        .get(
            &app,
            "/admin-api/system/notify-template/page?pageNo=1&pageSize=10&code=rust-it",
        )
        .await;
    assert_eq!(ok(&page)["total"], 1);
    let simple = admin_b
        .get(&app, "/admin-api/system/notify-template/simple-list")
        .await;
    assert!(
        ok(&simple)
            .as_array()
            .unwrap()
            .iter()
            .any(|t| t["code"] == "rust-it-a")
    );

    // 发送：缺参数、成功、关闭的模板
    let body = admin_a
        .send(&app, Method::POST, "/admin-api/system/notify-template/send-notify", Some(json!({"userId": user_a, "userType": 2, "templateCode": "rust-it-a", "templateParams": {"name": "芋艿"}})))
        .await;
    assert_eq!(error(&body), (1_002_028_000, "模板参数(n)缺失".into()));
    let body = admin_a
        .send(&app, Method::POST, "/admin-api/system/notify-template/send-notify", Some(json!({"userId": user_a, "userType": 2, "templateCode": "rust-it-nope", "templateParams": {}})))
        .await;
    assert_eq!(error(&body), (1_002_026_000, "站内信模版不存在".into()));
    let message_id = id_of(
        &admin_a
            .send(&app, Method::POST, "/admin-api/system/notify-template/send-notify", Some(json!({"userId": user_a, "userType": 2, "templateCode": "rust-it-a", "templateParams": {"name": "芋艿", "n": 3}})))
            .await,
    );
    let second = id_of(
        &admin_a
            .send(&app, Method::POST, "/admin-api/system/notify-template/send-notify", Some(json!({"userId": user_a, "userType": 2, "templateCode": "rust-it-a", "templateParams": {"name": "B", "n": 1}})))
            .await,
    );
    let body = admin_a
        .send(&app, Method::PUT, "/admin-api/system/notify-template/update", Some(json!({"id": template_id, "name": "rust-it 模板", "code": "rust-it-a", "type": 1, "nickname": "系统", "content": "关闭了", "status": 1})))
        .await;
    ok(&body);
    let body = admin_a
        .send(&app, Method::POST, "/admin-api/system/notify-template/send-notify", Some(json!({"userId": user_a, "userType": 2, "templateCode": "rust-it-a", "templateParams": {}})))
        .await;
    assert!(ok(&body).is_null(), "关闭的模板不发送");

    // 我的站内信
    let mine = admin_a
        .get(
            &app,
            "/admin-api/system/notify-message/my-page?pageNo=1&pageSize=10",
        )
        .await;
    assert_eq!(ok(&mine)["total"], 2);
    let first = &ok(&mine)["list"][1];
    assert_eq!(as_id(&first["id"]), message_id);
    assert_eq!(first["templateContent"], "你好 芋艿，你有 3 条待办");
    assert_eq!(first["templateParams"], json!({"name": "芋艿", "n": 3}));
    assert_eq!(first["readStatus"], false);
    let unread = admin_a
        .get(&app, "/admin-api/system/notify-message/get-unread-count")
        .await;
    assert_eq!(ok(&unread), 2);
    let list = admin_a
        .get(
            &app,
            "/admin-api/system/notify-message/get-unread-list?size=1",
        )
        .await;
    assert_eq!(as_id(&ok(&list)[0]["id"]), second);
    ok(&admin_a
        .send(
            &app,
            Method::PUT,
            &format!("/admin-api/system/notify-message/update-read?ids={message_id}"),
            None,
        )
        .await);
    let unread = admin_a
        .get(&app, "/admin-api/system/notify-message/get-unread-count")
        .await;
    assert_eq!(ok(&unread), 1);
    let read = admin_a
        .get(
            &app,
            "/admin-api/system/notify-message/my-page?pageNo=1&pageSize=10&readStatus=true",
        )
        .await;
    assert_eq!(ok(&read)["total"], 1);
    assert!(ok(&read)["list"][0]["readTime"].is_number());
    ok(&admin_a
        .send(
            &app,
            Method::PUT,
            "/admin-api/system/notify-message/update-all-read",
            None,
        )
        .await);
    assert_eq!(
        ok(&admin_a
            .get(&app, "/admin-api/system/notify-message/get-unread-count")
            .await),
        0
    );

    // 管理分页与租户隔离
    let page = admin_a.get(&app, &format!("/admin-api/system/notify-message/page?pageNo=1&pageSize=10&userId={user_a}&templateCode=rust-it")).await;
    assert_eq!(ok(&page)["total"], 2);
    let page = admin_b
        .get(
            &app,
            "/admin-api/system/notify-message/page?pageNo=1&pageSize=10&templateCode=rust-it",
        )
        .await;
    assert_eq!(ok(&page)["total"], 0, "租户 B 看不到租户 A 的站内信");
    let got = admin_b
        .get(
            &app,
            &format!("/admin-api/system/notify-message/get?id={message_id}"),
        )
        .await;
    assert!(ok(&got).is_null());

    // 删除模板
    ok(&admin_a
        .send(
            &app,
            Method::DELETE,
            &format!("/admin-api/system/notify-template/delete?id={template_id}"),
            None,
        )
        .await);
    let body = admin_a
        .send(
            &app,
            Method::DELETE,
            &format!("/admin-api/system/notify-template/delete?id={template_id}"),
            None,
        )
        .await;
    assert_eq!(error(&body), (1_002_026_000, "站内信模版不存在".into()));

    execute(
        &app.db,
        "DELETE FROM system_notify_template WHERE code LIKE 'rust-it-%'",
        vec![],
    )
    .await;
    fixture.cleanup(&app.db).await;
}

// ========== 定时任务 ==========

async fn job_logs(db: &DatabaseConnection, job_id: i64) -> Vec<(i64, i64, String)> {
    query(
        db,
        "SELECT CAST(execute_index AS SIGNED) AS i, CAST(status AS SIGNED) AS s, COALESCE(result, '') AS r FROM infra_job_log WHERE job_id = ? ORDER BY id",
        vec![job_id.into()],
    )
    .await
    .iter()
    .map(|row| {
        (row.try_get::<i64>("", "i").unwrap(), row.try_get::<i64>("", "s").unwrap(), row.try_get::<String>("", "r").unwrap())
    })
    .collect()
}

async fn finished_logs(db: &DatabaseConnection, job_id: i64) -> Vec<(i64, i64, String)> {
    job_logs(db, job_id)
        .await
        .into_iter()
        .filter(|(_, status, _)| *status != 0)
        .collect()
}

/// `Integer` 参数越界报类型错误；`int` 范围内但超出列宽的由数据库拒绝。都不写库。
#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn integer_params_out_of_range() {
    let mut app = TestApp::new().await;
    app.serve(yudao_server::AppOptions::default()).await;
    let fixture = Fixture::new("c-int");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let (admin, user) = super_admin(&app, &fixture, tenant, "rustcintadm").await;
    execute(
        &app.db,
        "INSERT INTO infra_api_error_log (trace_id, user_id, user_type, application_name, request_method, request_url, \
         request_params, user_ip, user_agent, exception_time, exception_name, exception_message, \
         exception_root_cause_message, exception_stack_trace, exception_class_name, exception_file_name, \
         exception_method_name, exception_line_number, process_status, tenant_id) \
         VALUES ('', 0, 2, 'rust-it-int', 'GET', '/admin-api/rust-it-int', '{}', '127.0.0.1', 'it', NOW(), \
         'E', 'm', 'r', 's', '', '', '', 0, 0, ?)",
        vec![tenant.into()],
    )
    .await;
    let log_id = count(
        &app.db,
        "SELECT id FROM infra_api_error_log WHERE tenant_id = ?",
        vec![tenant.into()],
    )
    .await;

    let overflow = "2147483648";
    for (method, uri, name) in [
        (
            Method::PUT,
            "infra/job/update-status?id=1&status=",
            "status",
        ),
        (Method::GET, "infra/job/get_next_times?id=1&count=", "count"),
        (
            Method::PUT,
            "infra/api-error-log/update-status?id=1&processStatus=",
            "processStatus",
        ),
        (
            Method::GET,
            "system/auth/social-auth-redirect?redirectUri=x&type=",
            "type",
        ),
    ] {
        let body = admin
            .send(&app, method, &format!("/admin-api/{uri}{overflow}"), None)
            .await;
        assert_eq!(
            error(&body),
            (
                400,
                format!(
                    "请求参数类型错误:Method parameter '{name}': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Integer'; For input string: \"{overflow}\""
                )
            )
        );
    }

    // 65537 截成 16 位是 1，不能存成「已处理」
    for value in [40_000, 65_537] {
        let uri = format!(
            "/admin-api/infra/api-error-log/update-status?id={log_id}&processStatus={value}"
        );
        let body = admin.send(&app, Method::PUT, &uri, None).await;
        assert_eq!(body["code"], 500, "{body}");
        let rows = query(
            &app.db,
            "SELECT process_status FROM infra_api_error_log WHERE id = ?",
            vec![log_id.into()],
        )
        .await;
        assert_eq!(get_int(&rows[0], "process_status"), Some(0));
    }

    let file = json!({"configId": 0, "path": "rust-it-int.txt", "name": "rust-it-int.txt",
        "url": "http://127.0.0.1/rust-it-int.txt", "type": "text/plain", "size": 4_294_967_297_i64});
    let body = admin
        .send(
            &app,
            Method::POST,
            "/admin-api/infra/file/create",
            Some(file),
        )
        .await;
    assert_eq!(body["code"], 500, "{body}");
    let files = "SELECT COUNT(*) FROM infra_file WHERE path = 'rust-it-int.txt'";
    assert_eq!(count(&app.db, files, vec![]).await, 0);

    let config = |id: Option<i64>, storage: i32| json!({"id": id, "name": "rust-it-int", "storage": storage, "config": {"domain": "http://127.0.0.1"}});
    let uri = "/admin-api/infra/file-config/create";
    let id = id_of(
        &admin
            .send(&app, Method::POST, uri, Some(config(None, 1)))
            .await,
    );
    let uri = "/admin-api/infra/file-config/update";
    let body = admin
        .send(&app, Method::PUT, uri, Some(config(Some(id), 65_537)))
        .await;
    assert_eq!(body["code"], 500, "{body}");
    let uri = format!("/admin-api/infra/file-config/get?id={id}");
    assert_eq!(ok(&admin.get(&app, &uri).await)["storage"], 1);
    let uri = format!("/admin-api/infra/file-config/delete?id={id}");
    ok(&admin.send(&app, Method::DELETE, &uri, None).await);

    // 没有枚举校验的字段：65536、65537 截成 16 位是 0、1，不能写进库
    for (path, table, column, body) in [
        (
            "dict-type",
            "system_dict_type",
            "type",
            json!({"name": "rust-it-int", "type": "rust-it-int", "status": 65_536}),
        ),
        (
            "menu",
            "system_menu",
            "name",
            json!({"name": "rust-it-int", "type": 65_539, "sort": 1, "parentId": 0, "status": 0}),
        ),
        (
            "menu",
            "system_menu",
            "name",
            json!({"name": "rust-it-int", "type": 3, "sort": 1, "parentId": 0, "status": 65_536}),
        ),
        (
            "notice",
            "system_notice",
            "title",
            json!({"title": "rust-it-int", "type": 65_537, "content": "x", "status": 0}),
        ),
        (
            "notice",
            "system_notice",
            "title",
            json!({"title": "rust-it-int", "type": 1, "content": "x", "status": 65_536}),
        ),
        (
            "notify-template",
            "system_notify_template",
            "code",
            json!({"name": "x", "code": "rust-it-int", "nickname": "x", "content": "x", "type": 65_537, "status": 0}),
        ),
        (
            "user",
            "system_users",
            "username",
            json!({"username": "rustitint", "nickname": "x", "password": "pass1234", "sex": 65_537}),
        ),
    ] {
        let key = body[column].as_str().unwrap().to_owned();
        let uri = format!("/admin-api/system/{path}/create");
        let result = admin.send(&app, Method::POST, &uri, Some(body)).await;
        assert_eq!(result["code"], 500, "{path}: {result}");
        let sql = format!("SELECT COUNT(*) FROM {table} WHERE {column} = ?");
        assert_eq!(count(&app.db, &sql, vec![key.into()]).await, 0, "{path}");
    }
    let uri = "/admin-api/system/user/profile/update";
    let body = admin
        .send(&app, Method::PUT, uri, Some(json!({"sex": 65_537})))
        .await;
    assert_eq!(body["code"], 500, "{body}");
    let changed = "SELECT COUNT(*) FROM system_users WHERE id = ? AND sex = 1";
    assert_eq!(count(&app.db, changed, vec![user.into()]).await, 0);
    fixture.cleanup(&app.db).await;
}

#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn job_crud_trigger_retry_and_clean() {
    let mut app = TestApp::new().await;
    // 所有请求共用一份应用，才能共用同一个调度器
    app.serve(yudao_server::AppOptions::default()).await;
    let fixture = Fixture::new("c-job");
    fixture.cleanup(&app.db).await;
    execute(&app.db, "DELETE FROM infra_job_log WHERE job_id IN (SELECT id FROM infra_job WHERE name LIKE 'rust-it%')", vec![]).await;
    execute(
        &app.db,
        "DELETE FROM infra_job WHERE name LIKE 'rust-it%'",
        vec![],
    )
    .await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let (admin, _) = super_admin(&app, &fixture, tenant, "rustcjobadm").await;
    fixture
        .user(&app.db, tenant, "rustcjobplain", "pass1234", 0)
        .await;
    let plain = login(&app, tenant, "rustcjobplain", "pass1234").await;
    let body = plain
        .get(&app, "/admin-api/infra/job/page?pageNo=1&pageSize=10")
        .await;
    assert_eq!(body["code"], 403, "{body}");

    // 创建的校验顺序：CRON → 处理器重复 → 处理器存在
    let create = |handler: &str, cron: &str| json!({"name": "rust-it 任务", "handlerName": handler, "cronExpression": cron, "retryCount": 0, "retryInterval": 0});
    let body = admin.send(&app, Method::POST, "/admin-api/infra/job/create", Some(json!({"name": "", "handlerName": "x", "cronExpression": "0 0 3 * * ?", "retryCount": 0}))).await;
    assert_eq!(
        error(&body),
        (400, "请求参数不正确:任务名称不能为空".into())
    );
    let body = admin
        .send(
            &app,
            Method::POST,
            "/admin-api/infra/job/create",
            Some(create("tokenCleanJob", "0 0 3 * * *")),
        )
        .await;
    assert_eq!(error(&body), (1_001_001_005, "CRON 表达式不正确".into()));
    let body = admin
        .send(
            &app,
            Method::POST,
            "/admin-api/infra/job/create",
            Some(create("demoJob", "0 0 3 * * ?")),
        )
        .await;
    assert_eq!(
        error(&body),
        (1_001_001_001, "定时任务的处理器已经存在".into())
    );
    let body = admin
        .send(
            &app,
            Method::POST,
            "/admin-api/infra/job/create",
            Some(create("rustItNoSuchJob", "0 0 3 * * ?")),
        )
        .await;
    assert_eq!(
        error(&body),
        (
            1_001_001_006,
            "定时任务的处理器 Bean 不存在，注意 Bean 默认首字母小写".into()
        )
    );

    // 增改查、状态切换
    let id = id_of(
        &admin
            .send(
                &app,
                Method::POST,
                "/admin-api/infra/job/create",
                Some(create("tokenCleanJob", "0 0 3 1 1 ? 2099")),
            )
            .await,
    );
    let got = admin
        .get(&app, &format!("/admin-api/infra/job/get?id={id}"))
        .await;
    assert_eq!(ok(&got)["status"], 1);
    assert_eq!(ok(&got)["monitorTimeout"], 0);
    let next = admin
        .get(
            &app,
            &format!("/admin-api/infra/job/get_next_times?id={id}&count=3"),
        )
        .await;
    assert_eq!(ok(&next).as_array().unwrap().len(), 1, "2099 年只触发一次");
    let page = admin
        .get(
            &app,
            "/admin-api/infra/job/page?pageNo=1&pageSize=10&handlerName=tokenClean&status=1",
        )
        .await;
    assert_eq!(ok(&page)["total"], 1);
    let update = json!({"id": id, "name": "rust-it 任务2", "handlerName": "tokenCleanJob", "cronExpression": "0 0 4 * * ?", "retryCount": 1, "retryInterval": 5});
    ok(&admin
        .send(
            &app,
            Method::PUT,
            "/admin-api/infra/job/update",
            Some(update.clone()),
        )
        .await);
    let next = admin
        .get(
            &app,
            &format!("/admin-api/infra/job/get_next_times?id={id}"),
        )
        .await;
    assert_eq!(ok(&next).as_array().unwrap().len(), 5);
    let body = admin
        .send(
            &app,
            Method::PUT,
            &format!("/admin-api/infra/job/update-status?id={id}&status=3"),
            None,
        )
        .await;
    assert_eq!(
        error(&body),
        (1_001_001_002, "只允许修改为开启或者关闭状态".into())
    );
    let body = admin
        .send(
            &app,
            Method::PUT,
            &format!("/admin-api/infra/job/update-status?id={id}&status=1"),
            None,
        )
        .await;
    assert_eq!(
        error(&body),
        (1_001_001_003, "定时任务已经处于该状态，无需修改".into())
    );
    ok(&admin
        .send(
            &app,
            Method::PUT,
            &format!("/admin-api/infra/job/update-status?id={id}&status=2"),
            None,
        )
        .await);
    let body = admin
        .send(
            &app,
            Method::PUT,
            "/admin-api/infra/job/update",
            Some(update),
        )
        .await;
    assert_eq!(
        error(&body),
        (1_001_001_004, "只有开启状态的任务，才可以修改".into())
    );

    // 手动触发：真实执行 tokenCleanJob，写一条成功日志
    ok(&admin
        .send(
            &app,
            Method::PUT,
            &format!("/admin-api/infra/job/trigger?id={id}"),
            None,
        )
        .await);
    assert!(
        wait_until(10, || async {
            !finished_logs(&app.db, id).await.is_empty()
        })
        .await,
        "触发后写日志"
    );
    let logs = finished_logs(&app.db, id).await;
    assert_eq!(logs.len(), 1);
    assert_eq!(logs[0].0, 1);
    assert_eq!(logs[0].1, 1, "成功: {logs:?}");
    assert!(
        logs[0].2.starts_with("定时执行清理刷新令牌数量 "),
        "{logs:?}"
    );
    let log_page = admin
        .get(
            &app,
            &format!("/admin-api/infra/job-log/page?pageNo=1&pageSize=10&jobId={id}&status=1"),
        )
        .await;
    assert_eq!(ok(&log_page)["total"], 1);
    let log_id = as_id(&ok(&log_page)["list"][0]["id"]);
    let log = admin
        .get(&app, &format!("/admin-api/infra/job-log/get?id={log_id}"))
        .await;
    assert_eq!(ok(&log)["handlerName"], "tokenCleanJob");
    assert!(ok(&log)["duration"].is_number());

    // 日志清理任务（种子 27，jobLogCleanJob）：物理删除 14 天前的日志
    execute(
        &app.db,
        "INSERT INTO infra_job_log (job_id, handler_name, execute_index, begin_time, status, create_time) VALUES (?, 'rust-it-old', 1, '2020-01-01 00:00:00', 1, '2020-01-01 00:00:00')",
        vec![id.into()],
    )
    .await;
    ok(&admin
        .send(
            &app,
            Method::PUT,
            "/admin-api/infra/job/trigger?id=27",
            None,
        )
        .await);
    assert!(
        wait_until(10, || async {
            count(
                &app.db,
                "SELECT COUNT(*) FROM infra_job_log WHERE handler_name = 'rust-it-old'",
                vec![],
            )
            .await
                == 0
        })
        .await,
        "过期日志被清理"
    );

    // 失败与重试：处理器未注册的任务，按秒调度，每次触发写 1 + retryCount 条失败日志
    let result = execute(
        &app.db,
        "INSERT INTO infra_job (name, status, handler_name, cron_expression, retry_count, retry_interval, monitor_timeout) VALUES ('rust-it 重试', 2, 'rustItMissingJob', '* * * * * ?', 2, 10, 0)",
        vec![],
    )
    .await;
    let retry_id = i64::try_from(result.last_insert_id()).unwrap();
    ok(&admin
        .send(
            &app,
            Method::PUT,
            &format!("/admin-api/infra/job/trigger?id={retry_id}"),
            None,
        )
        .await);
    assert!(
        wait_until(10, || async {
            finished_logs(&app.db, retry_id).await.len() == 1
        })
        .await
    );
    tokio::time::sleep(Duration::from_millis(300)).await;
    let logs = finished_logs(&app.db, retry_id).await;
    assert_eq!(logs.len(), 1, "手动触发不重试: {logs:?}");
    assert_eq!(logs[0].1, 2);
    assert!(logs[0].2.contains("rustItMissingJob"), "{logs:?}");
    ok(&admin
        .send(
            &app,
            Method::PUT,
            &format!("/admin-api/infra/job/update-status?id={retry_id}&status=1"),
            None,
        )
        .await);
    assert!(
        wait_until(10, || async {
            finished_logs(&app.db, retry_id).await.len() >= 4
        })
        .await,
        "按秒调度并重试"
    );
    ok(&admin
        .send(
            &app,
            Method::PUT,
            &format!("/admin-api/infra/job/update-status?id={retry_id}&status=2"),
            None,
        )
        .await);
    tokio::time::sleep(Duration::from_millis(500)).await;
    let stopped = job_logs(&app.db, retry_id).await;
    tokio::time::sleep(Duration::from_millis(1500)).await;
    let later = job_logs(&app.db, retry_id).await;
    assert_eq!(stopped.len(), later.len(), "暂停后不再调度");
    let indexes: Vec<i64> = later.iter().skip(1).map(|(index, _, _)| *index).collect();
    assert!(
        indexes.len() >= 3 && indexes.len().is_multiple_of(3),
        "{later:?}"
    );
    assert!(
        indexes.chunks(3).all(|chunk| chunk == [1, 2, 3]),
        "重试序号: {later:?}"
    );
    assert!(later.iter().all(|(_, status, _)| *status == 2));

    // 删除
    ok(&admin
        .send(
            &app,
            Method::DELETE,
            &format!("/admin-api/infra/job/delete-list?ids={id},{retry_id}"),
            None,
        )
        .await);
    let body = admin
        .send(
            &app,
            Method::DELETE,
            &format!("/admin-api/infra/job/delete?id={id}"),
            None,
        )
        .await;
    assert_eq!(error(&body), (1_001_001_000, "定时任务不存在".into()));
    let next = admin
        .get(
            &app,
            &format!("/admin-api/infra/job/get_next_times?id={id}"),
        )
        .await;
    assert_eq!(ok(&next), &json!([]));

    execute(
        &app.db,
        "DELETE FROM infra_job_log WHERE job_id IN (?, ?)",
        vec![id.into(), retry_id.into()],
    )
    .await;
    execute(
        &app.db,
        "DELETE FROM infra_job WHERE name LIKE 'rust-it%'",
        vec![],
    )
    .await;
    fixture.cleanup(&app.db).await;
}

#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn demo_job_runs_per_tenant() {
    let mut app = TestApp::new().await;
    app.serve(yudao_server::AppOptions::default()).await;
    let fixture = Fixture::new("c-demo");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let (admin, _) = super_admin(&app, &fixture, tenant, "rustcdemoadm").await;
    fixture
        .user(&app.db, tenant, "rustcdemo2", "pass1234", 0)
        .await;
    let before = job_logs(&app.db, 33).await.len();
    ok(&admin
        .send(
            &app,
            Method::PUT,
            "/admin-api/infra/job/trigger?id=33",
            None,
        )
        .await);
    assert!(
        wait_until(10, || async {
            finished_logs(&app.db, 33).await.len() > before
        })
        .await
    );
    let (_, status, result) = finished_logs(&app.db, 33).await.pop().unwrap();
    assert_eq!(status, 1);
    let result: Json = serde_json::from_str(&result).unwrap();
    assert_eq!(result[tenant.to_string()], "用户数量：2", "{result}");
    assert!(result["1"].as_str().unwrap().starts_with("用户数量："));
    fixture.cleanup(&app.db).await;
}

// ========== Redis 监控与 SSE 配置 ==========

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn redis_monitor_and_sse_helpers() {
    let app = TestApp::new().await;
    let fixture = Fixture::new("c-monitor");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let (admin, _) = super_admin(&app, &fixture, tenant, "rustcmonadm").await;

    let info = admin
        .get(&app, "/admin-api/infra/redis/get-monitor-info")
        .await;
    let data = ok(&info);
    assert!(data["info"]["redis_version"].is_string(), "{data}");
    assert!(data["dbSize"].as_i64().unwrap() >= 1);
    let stats = data["commandStats"].as_array().unwrap();
    assert!(
        stats
            .iter()
            .any(|stat| stat["command"] == "info" && stat["calls"].as_i64().unwrap() >= 1),
        "{stats:?}"
    );

    // 默认只开 WebSocket
    let config = admin.get(&app, "/admin-api/infra/sse/get-config").await;
    assert_eq!(
        ok(&config),
        &json!({"sseEnabled": false, "ssePath": null, "sseHeartbeatInterval": null, "sseRetryInterval": null, "websocketEnabled": true})
    );
    let body = admin
        .send(
            &app,
            Method::POST,
            "/admin-api/infra/sse/send-demo",
            Some(json!({"text": ""})),
        )
        .await;
    assert_eq!(
        error(&body),
        (400, "请求参数不正确:消息内容不能为空".into())
    );
    let body = admin
        .send(
            &app,
            Method::POST,
            "/admin-api/infra/sse/send-demo",
            Some(json!({"text": "hi"})),
        )
        .await;
    assert_eq!(
        error(&body),
        (501, "SSE 未开启，请配置 yudao.sse.enable=true".into())
    );
    let body = admin.get(&app, "/infra/sse/connect").await;
    assert_eq!(body["code"], 404, "SSE 未开启时没有连接入口: {body}");
    fixture.cleanup(&app.db).await;
}

#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用 MySQL 与 Redis"]
async fn sse_demo_send_reaches_connection() {
    let mut app = TestApp::new().await;
    let options = yudao_server::AppOptions {
        sse: SseConfig {
            enable: true,
            ..SseConfig::default()
        },
        ..yudao_server::AppOptions::default()
    };
    let addr = app.serve(options).await;
    let fixture = Fixture::new("c-sse");
    fixture.cleanup(&app.db).await;
    let tenant = fixture.tenant(&app.db, "a", 0, "2099-01-01 00:00:00").await;
    let (admin, user) = super_admin(&app, &fixture, tenant, "rustcsseadm").await;
    let config = admin.get(&app, "/admin-api/infra/sse/get-config").await;
    assert_eq!(ok(&config)["sseEnabled"], true);
    assert_eq!(ok(&config)["ssePath"], "/infra/sse");
    assert_eq!(ok(&config)["sseHeartbeatInterval"], 25000);
    let mut sse = SseClient::connect(addr, &admin).await;
    assert!(sse.read_until("connected", 3000).await, "{}", sse.buffer);
    let body = admin
        .send(
            &app,
            Method::POST,
            "/admin-api/infra/sse/send-demo",
            Some(json!({"text": "sse-hi", "toUserId": user})),
        )
        .await;
    let event_id = ok(&body).as_str().unwrap().to_owned();
    assert!(sse.read_until("sse-hi", 3000).await, "{}", sse.buffer);
    assert!(sse.buffer.contains("demo-sse-test"));
    assert!(sse.buffer.contains(&event_id));
    fixture.cleanup(&app.db).await;
}
