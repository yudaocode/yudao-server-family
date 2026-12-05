//! 在线推送：WebSocket（`/infra/ws`）与 SSE（`/infra/sse`），单节点的进程内（Local）发送器。
//!
//! 对应 Java `yudao-spring-boot-starter-websocket` 的 `websocket` 与 `sse` 两部分：
//! - WebSocket 默认开启。令牌取请求头 `Authorization` 或参数 `token`（访问令牌或刷新令牌），
//!   由全局认证层解析；文本 `ping` 回 `pong`；业务帧是 `{"type", "content"}`，`content` 为 JSON 字符串。
//! - SSE 默认关闭（`yudao.sse.enable=false`）。首帧 `connected`，业务帧 `id`/`event`/`data`，
//!   按心跳间隔发注释帧 `: ping <毫秒>`，令牌过期时以 `TOKEN_INVALID` 关闭。
//! - 同一用户同一 `clientId` 重复连接时，旧连接以 `REPLACED` 关闭。WebSocket 的 `clientId` 不合法时
//!   忽略（Java `LoginUserHandshakeInterceptor`）；SSE 的 `clientId` 为空串按未传，非空且不合法时 400
//!   （Java `SseController#connect`）。同一用户不带 `clientId` 可以有多条连接。
//!
//! 推送必须指定租户，只发给该租户内按用户类型（可选用户编号）匹配的连接。Java 取
//! `TenantContextHolder`，忽略租户时为 null 会发给全部租户；Rust 不提供不带租户的广播。
//! Redis 与 MQ 发送器没有实现。
//!
//! 连接生命周期（Rust 的有界策略，Java 只在 SSE 心跳检查过期）：
//! - 每个连接的发送队列最多 [`QUEUE_CAPACITY`] 条，积压满时断开该连接（Java WebSocket 用
//!   `ConcurrentWebSocketSessionDecorator` 的 5 秒、100 KB 上限断开慢连接）；断开时从连接表移除。
//! - 每隔 [`PushConfig::credential_check_interval`] 用建立连接时的令牌重新校验：令牌过期、被删除
//!   （登出、账号禁用或删除）或不再属于同一用户时断开。WebSocket 以关闭码 4401 `TOKEN_INVALID`
//!   关闭，SSE 发送 `close: TOKEN_INVALID`。数据库暂时不可用时保留连接、记警告。
//! - SSE 连接满 [`PushConfig::sse_emitter_timeout`]（Java `emitter-timeout` 默认 30 分钟）后结束，
//!   由浏览器按 `retry` 重连并重新认证。

use std::collections::HashMap;
use std::convert::Infallible;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use axum::extract::ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade};
use axum::extract::{Query, State};
use axum::http::{HeaderMap, HeaderValue, StatusCode, Uri, header};
use axum::response::sse::{Event, Sse};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Extension, Router};
use chrono::NaiveDateTime;
use futures_util::Stream;
use serde::{Deserialize, Serialize};
use serde_json::json;
use tokio::sync::mpsc;

use crate::error::global::FORBIDDEN;
use crate::security::{Access, LoginUser, Security, bearer_token};
use crate::web::CommonResult;
use crate::{Error, Result};

/// 推送配置，对应 Java `yudao.websocket.*` 与 `yudao.sse.*`。
#[derive(Debug, Clone)]
pub struct PushConfig {
    pub websocket_enable: bool,
    pub websocket_path: String,
    pub sse_enable: bool,
    pub sse_path: String,
    pub sse_heartbeat_interval: Duration,
    pub sse_retry_interval: Duration,
    /// SSE 连接的最长时长，对应 Java `yudao.sse.emitter-timeout`。
    pub sse_emitter_timeout: Duration,
    /// 长连接重新校验令牌的间隔（Rust 新增，默认与心跳相同）。
    pub credential_check_interval: Duration,
}

/// 每个连接的发送队列长度。
pub const QUEUE_CAPACITY: usize = 256;
/// WebSocket 因令牌失效关闭时的关闭码（自定义区间，Java 的 `REPLACED` 为 4001）。
const WS_CLOSE_TOKEN_INVALID: u16 = 4401;

impl Default for PushConfig {
    fn default() -> Self {
        Self {
            websocket_enable: true,
            websocket_path: "/infra/ws".into(),
            sse_enable: false,
            sse_path: "/infra/sse".into(),
            sse_heartbeat_interval: Duration::from_secs(25),
            sse_retry_interval: Duration::from_secs(5),
            sse_emitter_timeout: Duration::from_secs(30 * 60),
            credential_check_interval: Duration::from_secs(25),
        }
    }
}

/// 客户端发来的 WebSocket 业务帧的处理器，对应 Java `WebSocketMessageListener`。
pub trait WsListener: Send + Sync + 'static {
    /// 处理的消息类型。
    fn message_type(&self) -> &'static str;
    /// `content` 是客户端帧里的 JSON 字符串。
    fn on_message(&self, hub: &PushHub, from: &Connection, content: &str);
}

/// 一条在线连接的身份。
#[derive(Debug, Clone)]
pub struct Connection {
    pub user_type: i16,
    pub user_id: i64,
    pub tenant_id: i64,
    pub client_id: Option<String>,
}

enum WsOut {
    Text(String),
    Close(u16, &'static str),
}

struct WsSession {
    who: Connection,
    tx: mpsc::Sender<WsOut>,
}

enum SseOut {
    Event(Event),
    Close(&'static str, bool),
}

struct SseSession {
    who: Connection,
    tx: mpsc::Sender<SseOut>,
}

#[derive(Default)]
struct Registry {
    ws: HashMap<u64, WsSession>,
    sse: HashMap<String, SseSession>,
}

/// 在线连接表与发送入口，server 建一份，注入各模块。
#[derive(Clone)]
pub struct PushHub {
    config: Arc<PushConfig>,
    registry: Arc<Mutex<Registry>>,
    listeners: Arc<HashMap<&'static str, Arc<dyn WsListener>>>,
    next_id: Arc<AtomicU64>,
}

/// `clientId` 只允许 `^[A-Za-z0-9_-]{1,64}$`。
fn valid_client_id(client_id: &str) -> bool {
    (1..=64).contains(&client_id.len())
        && client_id
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_' || byte == b'-')
}

fn matches(who: &Connection, user_type: i16, user_id: Option<i64>, tenant_id: i64) -> bool {
    who.user_type == user_type
        && user_id.is_none_or(|id| id == who.user_id)
        && tenant_id == who.tenant_id
}

/// 投递到一个连接的队列。队列满（慢连接）或已关闭时返回 `false`，由调用方从连接表移除；
/// 移除后发送端被丢弃，连接处理完已排队的消息后结束。
fn offer<T>(tx: &mpsc::Sender<T>, item: T, kind: &str, who: &Connection) -> bool {
    match tx.try_send(item) {
        Ok(()) => true,
        Err(mpsc::error::TrySendError::Full(_)) => {
            tracing::warn!(
                kind,
                user_id = who.user_id,
                tenant_id = who.tenant_id,
                capacity = QUEUE_CAPACITY,
                "[push] 发送队列已满，断开慢连接"
            );
            false
        }
        Err(mpsc::error::TrySendError::Closed(_)) => false,
    }
}

impl PushHub {
    pub fn new(config: PushConfig, listeners: Vec<Arc<dyn WsListener>>) -> Self {
        Self {
            config: Arc::new(config),
            registry: Arc::default(),
            listeners: Arc::new(
                listeners
                    .into_iter()
                    .map(|l| (l.message_type(), l))
                    .collect(),
            ),
            next_id: Arc::default(),
        }
    }

    pub fn config(&self) -> &PushConfig {
        &self.config
    }

    fn registry(&self) -> std::sync::MutexGuard<'_, Registry> {
        // 锁内只做表操作，不会 panic；中毒时沿用里面的数据
        self.registry
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// WebSocket 发送，对应 `WebSocketSenderApi#sendObject`：`content` 为 JSON 字符串。只发给
    /// `tenant_id` 租户的连接。返回投递的连接数。
    pub fn ws_send(
        &self,
        user_type: i16,
        user_id: Option<i64>,
        tenant_id: i64,
        message_type: &str,
        content: String,
    ) -> usize {
        if !self.config.websocket_enable {
            return 0;
        }
        let frame = serde_json::to_string(&WsFrame {
            r#type: message_type,
            content: &content,
        })
        .unwrap_or_default();
        let mut registry = self.registry();
        let mut sent = 0;
        let mut dropped = Vec::new();
        for (id, session) in registry
            .ws
            .iter()
            .filter(|(_, s)| matches(&s.who, user_type, user_id, tenant_id))
        {
            if offer(
                &session.tx,
                WsOut::Text(frame.clone()),
                "websocket",
                &session.who,
            ) {
                sent += 1;
            } else {
                dropped.push(*id);
            }
        }
        for id in dropped {
            registry.ws.remove(&id);
        }
        sent
    }

    /// SSE 发送，对应 `SseSenderApi#sendObject`。SSE 关闭时不发送（Java 同样静默）。只发给
    /// `tenant_id` 租户的连接。返回事件编号。
    pub fn sse_send(
        &self,
        user_type: i16,
        user_id: Option<i64>,
        tenant_id: i64,
        message_type: &str,
        content: String,
    ) -> Option<String> {
        if !self.config.sse_enable {
            return None;
        }
        let event_id = uuid::Uuid::new_v4().simple().to_string();
        let timestamp = crate::time::to_epoch_millis(crate::time::now());
        let data = serde_json::to_string(&SseData {
            r#type: message_type,
            content: &content,
            event_id: &event_id,
            timestamp,
        })
        .unwrap_or_default();
        let event_name: String = message_type
            .chars()
            .filter(|ch| *ch != '\r' && *ch != '\n')
            .collect();
        let event_name = if event_name.is_empty() {
            "message".to_owned()
        } else {
            event_name
        };
        let mut registry = self.registry();
        let mut dropped = Vec::new();
        for (id, session) in registry
            .sse
            .iter()
            .filter(|(_, s)| matches(&s.who, user_type, user_id, tenant_id))
        {
            let event = Event::default()
                .id(&event_id)
                .event(&event_name)
                .data(&data);
            if !offer(&session.tx, SseOut::Event(event), "sse", &session.who) {
                dropped.push(id.clone());
            }
        }
        for id in dropped {
            registry.sse.remove(&id);
        }
        Some(event_id)
    }

    /// 在线的 WebSocket 连接数（测试与监控用）。
    pub fn ws_count(&self) -> usize {
        self.registry().ws.len()
    }

    /// 在线的 SSE 连接数（测试与监控用）。
    pub fn sse_count(&self) -> usize {
        self.registry().sse.len()
    }

    /// 根路径下的 `/infra/ws`、`/infra/sse/connect`、`/infra/sse/close`（不带 `/admin-api` 前缀）。
    pub fn router(&self) -> Router {
        let mut router = Router::new();
        if self.config.websocket_enable {
            router = router.merge(
                Access::PERMIT_ALL.apply(
                    Router::new()
                        .route(&self.config.websocket_path, get(ws_upgrade))
                        .with_state(self.clone()),
                ),
            );
        }
        if self.config.sse_enable {
            let path = &self.config.sse_path;
            router = router.merge(
                Access::AUTHENTICATED.apply(
                    Router::new()
                        .route(&format!("{path}/connect"), get(sse_connect))
                        .route(&format!("{path}/close"), post(sse_close))
                        .with_state(self.clone()),
                ),
            );
        }
        router
    }

    fn register_ws(&self, who: Connection) -> (u64, mpsc::Receiver<WsOut>) {
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);
        let (tx, rx) = mpsc::channel(QUEUE_CAPACITY);
        let mut registry = self.registry();
        if who.client_id.is_some() {
            let replaced: Vec<u64> = registry
                .ws
                .iter()
                .filter(|(_, s)| same_client(&s.who, &who))
                .map(|(id, _)| *id)
                .collect();
            for old in replaced {
                if let Some(session) = registry.ws.remove(&old) {
                    // 队列满时发不出关闭帧：丢弃发送端，连接同样结束
                    let _ = session.tx.try_send(WsOut::Close(4001, "REPLACED"));
                }
            }
        }
        registry.ws.insert(id, WsSession { who, tx });
        (id, rx)
    }

    fn register_sse(&self, who: Connection) -> (String, mpsc::Receiver<SseOut>) {
        let id = format!("sse:{}", uuid::Uuid::new_v4().simple());
        let (tx, rx) = mpsc::channel(QUEUE_CAPACITY);
        let mut registry = self.registry();
        let replaced: Vec<String> = registry
            .sse
            .iter()
            .filter(|(_, s)| same_client(&s.who, &who))
            .map(|(id, _)| id.clone())
            .collect();
        for old in replaced {
            if let Some(session) = registry.sse.remove(&old) {
                let _ = session.tx.try_send(SseOut::Close("REPLACED", false));
            }
        }
        registry.sse.insert(id.clone(), SseSession { who, tx });
        (id, rx)
    }
}

/// 服务端发给 WebSocket 客户端的帧，字段顺序同 Java `JsonWebSocketMessage`。
#[derive(Serialize)]
struct WsFrame<'a> {
    r#type: &'a str,
    content: &'a str,
}

/// SSE 业务帧的 data，字段顺序同 Java。
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct SseData<'a> {
    r#type: &'a str,
    content: &'a str,
    event_id: &'a str,
    timestamp: i64,
}

/// 同一用户、同一显式 `clientId`。没有 `clientId` 的连接互不替换（Java `SseEmitterSessionManager`、
/// `WebSocketSessionManager` 只按非空 `clientId` 查重）。
fn same_client(a: &Connection, b: &Connection) -> bool {
    a.client_id.is_some()
        && a.user_type == b.user_type
        && a.user_id == b.user_id
        && a.tenant_id == b.tenant_id
        && a.client_id == b.client_id
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ConnectQuery {
    client_id: Option<String>,
}

fn connection(user: &LoginUser, client_id: Option<String>) -> Connection {
    Connection {
        user_type: user.user_type,
        user_id: user.id,
        tenant_id: user.tenant_id,
        client_id,
    }
}

/// 建立连接时的凭据，心跳时用来重新校验。
struct Credential {
    security: Option<Security>,
    token: Option<String>,
    expires_time: NaiveDateTime,
}

impl Credential {
    fn new(
        security: Option<Extension<Security>>,
        headers: &HeaderMap,
        uri: &Uri,
        user: &LoginUser,
    ) -> Self {
        Self {
            security: security.map(|Extension(security)| security),
            token: bearer_token(headers, uri),
            expires_time: user.expires_time,
        }
    }

    /// 令牌仍有效且属于同一用户。只有确定失效（过期、不存在、换了用户）才返回 `false`；
    /// 数据库等故障时保留连接。
    async fn still_valid(&self, who: &Connection) -> bool {
        if crate::time::now() >= self.expires_time {
            return false;
        }
        let (Some(security), Some(token)) = (&self.security, &self.token) else {
            return true;
        };
        match security.check_access_token(token).await {
            Ok(user) => {
                user.id == who.user_id
                    && user.user_type == who.user_type
                    && user.tenant_id == who.tenant_id
            }
            Err(Error::Service { .. }) => false,
            Err(error) => {
                tracing::warn!(%error, user_id = who.user_id, "[push] 重新校验令牌失败，保留连接");
                true
            }
        }
    }
}

fn check_ticker(period: Duration) -> tokio::time::Interval {
    let mut ticker = tokio::time::interval_at(tokio::time::Instant::now() + period, period);
    ticker.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    ticker
}

/// 握手：没有登录用户时拒绝（Java 拦截器返回 false）。
async fn ws_upgrade(
    State(hub): State<PushHub>,
    user: Option<Extension<LoginUser>>,
    security: Option<Extension<Security>>,
    headers: HeaderMap,
    uri: Uri,
    Query(query): Query<ConnectQuery>,
    upgrade: WebSocketUpgrade,
) -> Response {
    let Some(Extension(user)) = user else {
        return StatusCode::UNAUTHORIZED.into_response();
    };
    let client_id = query.client_id.filter(|id| valid_client_id(id));
    let who = connection(&user, client_id);
    let credential = Credential::new(security, &headers, &uri, &user);
    upgrade.on_upgrade(move |socket| run_ws(hub, who, credential, socket))
}

#[derive(Deserialize)]
struct ClientFrame {
    r#type: Option<String>,
    content: Option<String>,
}

async fn run_ws(hub: PushHub, who: Connection, credential: Credential, mut socket: WebSocket) {
    let (id, mut rx) = hub.register_ws(who.clone());
    let mut check = check_ticker(hub.config.credential_check_interval);
    loop {
        tokio::select! {
            _ = check.tick() => {
                if !credential.still_valid(&who).await {
                    let frame = CloseFrame { code: WS_CLOSE_TOKEN_INVALID, reason: "TOKEN_INVALID".into() };
                    let _ = socket.send(Message::Close(Some(frame))).await;
                    break;
                }
            }
            incoming = socket.recv() => {
                let Some(Ok(message)) = incoming else { break };
                match message {
                    Message::Text(text) => {
                        let text = text.as_str();
                        if text.is_empty() {
                            continue;
                        }
                        if text == "ping" {
                            if socket.send(Message::Text("pong".into())).await.is_err() {
                                break;
                            }
                            continue;
                        }
                        dispatch(&hub, &who, text);
                    }
                    Message::Close(_) => break,
                    _ => {}
                }
            }
            outgoing = rx.recv() => {
                match outgoing {
                    Some(WsOut::Text(text)) => {
                        if socket.send(Message::Text(text.into())).await.is_err() {
                            break;
                        }
                    }
                    Some(WsOut::Close(code, reason)) => {
                        let _ = socket.send(Message::Close(Some(CloseFrame { code, reason: reason.into() }))).await;
                        // 已被新连接替换，表里已移除
                        return;
                    }
                    None => break,
                }
            }
        }
    }
    hub.registry().ws.remove(&id);
}

/// 按 `type` 分发；JSON 不合法、类型为空或未知时只记日志（Java 同样不回帧）。
fn dispatch(hub: &PushHub, who: &Connection, text: &str) {
    let Ok(frame) = serde_json::from_str::<ClientFrame>(text) else {
        tracing::warn!(text, "[WebSocket] 消息不是合法的 JSON");
        return;
    };
    let Some(message_type) = frame.r#type.filter(|t| !t.is_empty()) else {
        tracing::warn!(text, "[WebSocket] 消息类型为空");
        return;
    };
    match hub.listeners.get(message_type.as_str()) {
        Some(listener) => {
            listener.on_message(hub, who, frame.content.as_deref().unwrap_or_default())
        }
        None => tracing::warn!(message_type, "[WebSocket] 没有对应的消息监听器"),
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Connected {
    connection_id: String,
    heartbeat_interval: u128,
    retry_interval: u128,
    server_time: i64,
}

/// `GET {path}/connect`：认证层已保证登录。
async fn sse_connect(
    State(hub): State<PushHub>,
    Extension(user): Extension<LoginUser>,
    security: Option<Extension<Security>>,
    headers: HeaderMap,
    uri: Uri,
    Query(query): Query<ConnectQuery>,
) -> Response {
    // Java：`StrUtil.isNotEmpty(clientId) && !matches` 时 `ResponseEntity.badRequest().build()`，
    // 即 HTTP 400、空响应体；空串按未传
    let client_id = match query.client_id.filter(|id| !id.is_empty()) {
        Some(id) if !valid_client_id(&id) => {
            return StatusCode::BAD_REQUEST.into_response();
        }
        other => other,
    };
    let credential = Credential::new(security, &headers, &uri, &user);
    let (connection_id, rx) = hub.register_sse(connection(&user, client_id));
    let config = hub.config.clone();
    let connected = Connected {
        connection_id: connection_id.clone(),
        heartbeat_interval: config.sse_heartbeat_interval.as_millis(),
        retry_interval: config.sse_retry_interval.as_millis(),
        server_time: crate::time::to_epoch_millis(crate::time::now()),
    };
    let first = Event::default()
        .retry(config.sse_retry_interval)
        .event("connected")
        .data(serde_json::to_string(&connected).unwrap_or_default());
    let stream = sse_stream(hub, connection_id, who_of(&user), credential, first, rx);
    let mut response = Sse::new(stream).into_response();
    let headers = response.headers_mut();
    headers.insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("text/event-stream;charset=UTF-8"),
    );
    headers.insert(
        header::CACHE_CONTROL,
        HeaderValue::from_static("no-cache, no-transform"),
    );
    headers.insert("X-Accel-Buffering", HeaderValue::from_static("no"));
    response
}

fn who_of(user: &LoginUser) -> Connection {
    connection(user, None)
}

struct SseState {
    hub: PushHub,
    connection_id: String,
    who: Connection,
    credential: Credential,
    first: Option<Event>,
    rx: mpsc::Receiver<SseOut>,
    heartbeat: tokio::time::Interval,
    check: tokio::time::Interval,
    deadline: tokio::time::Instant,
    done: bool,
}

impl Drop for SseState {
    fn drop(&mut self) {
        self.hub.registry().sse.remove(&self.connection_id);
    }
}

fn close_event(reason: &str, reconnect: bool) -> Event {
    let message = match reason {
        "REPLACED" => "连接已被替换",
        "CLIENT_CLOSE" => "客户端主动关闭",
        "SHUTDOWN" => "服务关闭",
        _ => "令牌已失效",
    };
    Event::default()
        .event("close")
        .data(json!({"reason": reason, "reconnect": reconnect, "message": message}).to_string())
}

fn sse_stream(
    hub: PushHub,
    connection_id: String,
    who: Connection,
    credential: Credential,
    first: Event,
    rx: mpsc::Receiver<SseOut>,
) -> impl Stream<Item = std::result::Result<Event, Infallible>> {
    let heartbeat = check_ticker(hub.config.sse_heartbeat_interval);
    let check = check_ticker(hub.config.credential_check_interval);
    let deadline = tokio::time::Instant::now() + hub.config.sse_emitter_timeout;
    let state = SseState {
        hub,
        connection_id,
        who,
        credential,
        first: Some(first),
        rx,
        heartbeat,
        check,
        deadline,
        done: false,
    };
    futures_util::stream::unfold(state, |mut state| async move {
        if state.done {
            return None;
        }
        if let Some(first) = state.first.take() {
            return Some((Ok(first), state));
        }
        loop {
            let event = tokio::select! {
                out = state.rx.recv() => match out {
                    Some(SseOut::Event(event)) => event,
                    Some(SseOut::Close(reason, reconnect)) => {
                        state.done = true;
                        close_event(reason, reconnect)
                    }
                    None => return None,
                },
                _ = state.heartbeat.tick() => {
                    let millis = crate::time::to_epoch_millis(crate::time::now());
                    Event::default().comment(format!("ping {millis}"))
                }
                _ = state.check.tick() => {
                    if state.credential.still_valid(&state.who).await {
                        continue;
                    }
                    state.done = true;
                    close_event("TOKEN_INVALID", false)
                }
                // Java emitter 超时：直接结束，浏览器按 retry 重连并重新认证
                _ = tokio::time::sleep_until(state.deadline) => return None,
            };
            return Some((Ok(event), state));
        }
    })
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct CloseQuery {
    connection_id: Option<String>,
}

/// `POST {path}/close`：只能关闭本人的连接。
async fn sse_close(
    State(hub): State<PushHub>,
    axum::Extension(user): axum::Extension<LoginUser>,
    Query(query): Query<CloseQuery>,
) -> Result<CommonResult<bool>> {
    let Some(connection_id) = query.connection_id else {
        return Err(Error::missing_param("connectionId"));
    };
    let mut registry = hub.registry();
    let Some(session) = registry.sse.get(&connection_id) else {
        return Ok(CommonResult::success(Some(false)));
    };
    if session.who.user_type != user.user_type
        || session.who.user_id != user.id
        || session.who.tenant_id != user.tenant_id
    {
        return Err(Error::service(FORBIDDEN));
    }
    if let Some(session) = registry.sse.remove(&connection_id) {
        let _ = session.tx.try_send(SseOut::Close("CLIENT_CLOSE", false));
    }
    Ok(CommonResult::success(Some(true)))
}

/// SSE 未开启时 `send-demo` 等入口的错误，对应 Java `NOT_IMPLEMENTED`。
pub fn sse_disabled() -> Error {
    Error::of(501, "SSE 未开启，请配置 yudao.sse.enable=true")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn client_id_rule() {
        assert!(valid_client_id("web-abc_1"));
        assert!(!valid_client_id(""));
        assert!(!valid_client_id("a b"));
        assert!(!valid_client_id(&"x".repeat(65)));
    }

    #[test]
    fn ws_send_filters_by_user_and_tenant() {
        let hub = PushHub::new(PushConfig::default(), Vec::new());
        let who = |user_id, tenant_id| Connection {
            user_type: 2,
            user_id,
            tenant_id,
            client_id: None,
        };
        let (_, mut a) = hub.register_ws(who(1, 10));
        let (_, mut b) = hub.register_ws(who(2, 20));
        assert_eq!(hub.ws_send(2, None, 10, "t", "{}".into()), 1);
        assert!(
            matches!(a.try_recv(), Ok(WsOut::Text(text)) if text == r#"{"type":"t","content":"{}"}"#)
        );
        assert!(b.try_recv().is_err());
        assert_eq!(hub.ws_send(2, Some(2), 20, "t", "{}".into()), 1);
        assert_eq!(hub.ws_send(2, Some(2), 10, "t", "{}".into()), 0);
        assert_eq!(hub.ws_send(1, None, 10, "t", "{}".into()), 0);
    }

    #[test]
    fn slow_connection_is_dropped_when_queue_is_full() {
        let hub = PushHub::new(PushConfig::default(), Vec::new());
        let who = |user_id| Connection {
            user_type: 2,
            user_id,
            tenant_id: 1,
            client_id: None,
        };
        let (_, mut slow) = hub.register_ws(who(1));
        let (_, mut fast) = hub.register_ws(who(2));
        for _ in 0..QUEUE_CAPACITY {
            assert_eq!(hub.ws_send(2, None, 1, "t", "{}".into()), 2);
            assert!(fast.try_recv().is_ok());
        }
        // 慢连接积压满：本次只投递给快连接，慢连接从表中移除
        assert_eq!(hub.ws_send(2, None, 1, "t", "{}".into()), 1);
        assert_eq!(hub.ws_count(), 1);
        // 慢连接仍能取完已排队的消息，然后通道关闭
        for _ in 0..QUEUE_CAPACITY {
            assert!(slow.try_recv().is_ok());
        }
        assert!(matches!(
            slow.try_recv(),
            Err(mpsc::error::TryRecvError::Disconnected)
        ));
    }

    #[test]
    fn same_client_is_replaced() {
        let hub = PushHub::new(PushConfig::default(), Vec::new());
        let who = Connection {
            user_type: 2,
            user_id: 1,
            tenant_id: 1,
            client_id: Some("c".into()),
        };
        let (_, mut old) = hub.register_ws(who.clone());
        let (_, _new) = hub.register_ws(who);
        assert!(matches!(old.try_recv(), Ok(WsOut::Close(4001, "REPLACED"))));
        assert_eq!(hub.ws_count(), 1);
    }

    /// 没有 `clientId` 的 SSE、WebSocket 连接互不替换；显式 `clientId` 只替换同一 ID。
    #[test]
    fn connections_without_client_id_coexist() {
        let hub = PushHub::new(PushConfig::default(), Vec::new());
        let anonymous = Connection {
            user_type: 2,
            user_id: 1,
            tenant_id: 1,
            client_id: None,
        };
        let (_, mut first) = hub.register_sse(anonymous.clone());
        let (_, mut second) = hub.register_sse(anonymous.clone());
        let named = Connection {
            client_id: Some("tab-1".into()),
            ..anonymous.clone()
        };
        let (_, mut third) = hub.register_sse(named.clone());
        assert!(first.try_recv().is_err());
        assert!(second.try_recv().is_err());
        assert_eq!(hub.registry().sse.len(), 3);
        let (_, _fourth) = hub.register_sse(named);
        assert!(matches!(
            third.try_recv(),
            Ok(SseOut::Close("REPLACED", false))
        ));
        assert!(first.try_recv().is_err());
        assert_eq!(hub.registry().sse.len(), 3);

        let (_, mut ws_first) = hub.register_ws(anonymous.clone());
        let (_, _ws_second) = hub.register_ws(anonymous);
        assert!(ws_first.try_recv().is_err());
        assert_eq!(hub.ws_count(), 2);
    }
}
