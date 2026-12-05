//! 在线推送：WebSocket（`/infra/ws`）与 SSE（`/infra/sse`），本地发送器与多实例的总线发送器。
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
//! `TenantContextHolder`，忽略租户时为 null 会发给全部租户；Rust 不发起不带租户的广播，
//! 但从总线收到其它实例（如 Java）的空租户消息时与 Java 一样不过滤租户。
//!
//! 发送器（[`SenderType`]）按 WebSocket、SSE 分别配置：`local` 直接投递本实例；`redis`、
//! `kafka`、`rabbitmq`、`rocketmq` 只发布到总线，各实例订阅后投递，报文与 Java 互通（见
//! `bus` 模块；分别由 cargo 特性 `ws-redis`、`mq-kafka`、`mq-rabbitmq`、`mq-rocketmq` 编入）。
//! 投递规则同 Java `AbstractWebSocketMessageSender#getSessionList` 与
//! `SseMessageSender#getConnectionList`：指定会话编号时只投该会话，否则按用户类型与用户编号；
//! 消息带租户时只投该租户的连接。
//!
//! 连接生命周期（Rust 的有界策略，Java 只在 SSE 心跳检查过期）：
//! - 每个连接的发送队列最多 [`QUEUE_CAPACITY`] 条，积压满时断开该连接（Java WebSocket 用
//!   `ConcurrentWebSocketSessionDecorator` 的 5 秒、100 KB 上限断开慢连接）；断开时从连接表移除。
//! - 每隔 [`PushConfig::credential_check_interval`] 用建立连接时的令牌重新校验：令牌过期、被删除
//!   （登出、账号禁用或删除）或不再属于同一用户时断开。WebSocket 以关闭码 4401 `TOKEN_INVALID`
//!   关闭，SSE 发送 `close: TOKEN_INVALID`。数据库暂时不可用时保留连接、记警告。
//! - SSE 连接满 [`PushConfig::sse_emitter_timeout`]（Java `emitter-timeout` 默认 30 分钟）后结束，
//!   由浏览器按 `retry` 重连并重新认证。

mod bus;
#[cfg(feature = "mq-kafka")]
mod kafka;
#[cfg(feature = "mq-rabbitmq")]
mod rabbitmq;
#[cfg(feature = "mq-rocketmq")]
mod rocketmq;

use std::collections::HashMap;
use std::convert::Infallible;
use std::sync::{Arc, Mutex, OnceLock};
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
use crate::json::JsonLong;
use crate::security::{Access, LoginUser, Security, bearer_token};
use crate::web::CommonResult;
use crate::{Error, Result};

pub use bus::{Kind, PushBrokers, PushMessage, PushSenderError, SenderNames, SenderType};

/// 推送配置，对应 Java `yudao.websocket.*` 与 `yudao.sse.*`。
#[derive(Debug, Clone)]
pub struct PushConfig {
    pub websocket_enable: bool,
    pub websocket_path: String,
    /// 对应 `yudao.websocket.sender-type`，默认 `local`。
    pub websocket_sender: SenderType,
    /// 对应 `yudao.websocket.sender-kafka` 等的主题、交换机名。
    pub websocket_names: SenderNames,
    pub sse_enable: bool,
    /// 对应 `yudao.sse.sender-type`，默认 `local`。
    pub sse_sender: SenderType,
    pub sse_names: SenderNames,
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
            websocket_sender: SenderType::Local,
            websocket_names: SenderNames::websocket_default(),
            sse_enable: false,
            sse_sender: SenderType::Local,
            sse_names: SenderNames::sse_default(),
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

/// 连接表。键是本实例生成的随机编号（WebSocket `ws:` 前缀、SSE `sse:` 前缀），总线上其它实例的
/// 会话编号（如 Tomcat 的十六进制自增编号）不会与之相同。
#[derive(Default)]
struct Registry {
    ws: HashMap<String, WsSession>,
    sse: HashMap<String, SseSession>,
}

/// 已启动的总线发布端。
#[derive(Default)]
struct Senders {
    websocket: Option<bus::Publisher>,
    sse: Option<bus::Publisher>,
}

/// 在线连接表与发送入口，server 建一份，注入各模块。
#[derive(Clone)]
pub struct PushHub {
    config: Arc<PushConfig>,
    registry: Arc<Mutex<Registry>>,
    listeners: Arc<HashMap<&'static str, Arc<dyn WsListener>>>,
    senders: Arc<OnceLock<Senders>>,
}

/// `clientId` 只允许 `^[A-Za-z0-9_-]{1,64}$`。
fn valid_client_id(client_id: &str) -> bool {
    (1..=64).contains(&client_id.len())
        && client_id
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_' || byte == b'-')
}

/// 消息是否投给这个连接，规则见模块说明。
fn selected(message: &PushMessage, id: &str, who: &Connection) -> bool {
    if message
        .tenant_id
        .is_some_and(|tenant| tenant != who.tenant_id)
    {
        return false;
    }
    if let Some(target) = message.target_id.as_deref().filter(|t| !t.is_empty()) {
        return target == id;
    }
    match (message.user_type, message.user_id) {
        (Some(user_type), Some(user_id)) => {
            user_type == i32::from(who.user_type) && user_id == who.user_id
        }
        (Some(user_type), None) => user_type == i32::from(who.user_type),
        _ => false,
    }
}

/// Java `SseEventEncoder#sanitizeField`：去掉回车换行。
fn sanitize_field(value: &str) -> String {
    value
        .chars()
        .filter(|ch| *ch != '\r' && *ch != '\n')
        .collect()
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
            senders: Arc::default(),
        }
    }

    /// 按配置连接总线发送器并订阅，本地发送器不需要。只能调用一次；发送器不是 `local` 时，
    /// 调用前的发送返回系统错误。
    pub async fn start_senders(
        &self,
        brokers: &PushBrokers,
    ) -> std::result::Result<(), PushSenderError> {
        if self.senders.get().is_some() {
            return Err(PushSenderError::AlreadyStarted);
        }
        let mut senders = Senders::default();
        for kind in [Kind::WebSocket, Kind::Sse] {
            let sender = self.sender_type(kind);
            if !self.enabled(kind) || sender == SenderType::Local {
                continue;
            }
            let names = match kind {
                Kind::WebSocket => &self.config.websocket_names,
                Kind::Sse => &self.config.sse_names,
            };
            let publisher = bus::start(self, kind, sender, names, brokers).await?;
            match kind {
                Kind::WebSocket => senders.websocket = Some(publisher),
                Kind::Sse => senders.sse = Some(publisher),
            }
        }
        self.senders
            .set(senders)
            .map_err(|_| PushSenderError::AlreadyStarted)
    }

    fn enabled(&self, kind: Kind) -> bool {
        match kind {
            Kind::WebSocket => self.config.websocket_enable,
            Kind::Sse => self.config.sse_enable,
        }
    }

    fn sender_type(&self, kind: Kind) -> SenderType {
        match kind {
            Kind::WebSocket => self.config.websocket_sender,
            Kind::Sse => self.config.sse_sender,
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
    /// `tenant_id` 租户的连接。WebSocket 关闭时不发送。总线发布失败时返回系统错误（Java Redis、
    /// RabbitMQ、RocketMQ 发送器同样抛出；Kafka 只记日志）。
    pub async fn ws_send(
        &self,
        user_type: i16,
        user_id: Option<i64>,
        tenant_id: i64,
        message_type: &str,
        content: String,
    ) -> Result<()> {
        if !self.config.websocket_enable {
            return Ok(());
        }
        let message = PushMessage::new(user_type, user_id, tenant_id, message_type, content);
        self.publish(Kind::WebSocket, &message).await
    }

    /// SSE 发送，对应 `SseSenderApi#sendObject`。SSE 关闭时不发送（Java 同样静默）、返回 `None`。
    /// 只发给 `tenant_id` 租户的连接。返回事件编号。
    pub async fn sse_send(
        &self,
        user_type: i16,
        user_id: Option<i64>,
        tenant_id: i64,
        message_type: &str,
        content: String,
    ) -> Result<Option<String>> {
        if !self.config.sse_enable {
            return Ok(None);
        }
        let message = PushMessage::new(user_type, user_id, tenant_id, message_type, content);
        self.publish(Kind::Sse, &message).await?;
        Ok(message.event_id)
    }

    /// 本地发送器直接投递；总线发送器只发布，由订阅（含本实例）投递。
    async fn publish(&self, kind: Kind, message: &PushMessage) -> Result<()> {
        let sender = self.sender_type(kind);
        if sender == SenderType::Local {
            self.deliver(kind, message);
            return Ok(());
        }
        let publisher = self.senders.get().and_then(|senders| match kind {
            Kind::WebSocket => senders.websocket.as_ref(),
            Kind::Sse => senders.sse.as_ref(),
        });
        let Some(publisher) = publisher else {
            return Err(Error::internal(format!(
                "推送发送器 {} 未启动",
                sender.as_str()
            )));
        };
        publisher.publish(kind, message).await
    }

    /// 投递给本实例匹配的连接，返回投递数。发送队列满或已关闭的连接从表中移除。
    pub(crate) fn deliver(&self, kind: Kind, message: &PushMessage) -> usize {
        match kind {
            Kind::WebSocket => self.deliver_ws(message),
            Kind::Sse => self.deliver_sse(message),
        }
    }

    fn deliver_ws(&self, message: &PushMessage) -> usize {
        // Java `JsonWebSocketMessage`
        let frame = serde_json::to_string(&WsFrame {
            r#type: message.message_type.as_deref(),
            content: message.message_content.as_deref(),
        })
        .unwrap_or_default();
        let mut registry = self.registry();
        let mut sent = 0;
        let mut dropped = Vec::new();
        for (id, session) in registry
            .ws
            .iter()
            .filter(|(id, s)| selected(message, id, &s.who))
        {
            if offer(
                &session.tx,
                WsOut::Text(frame.clone()),
                "websocket",
                &session.who,
            ) {
                sent += 1;
            } else {
                dropped.push(id.clone());
            }
        }
        for id in dropped {
            registry.ws.remove(&id);
        }
        sent
    }

    /// Java `SseEventEncoder#encodeMessage`：事件名为空白时用 `message`，事件编号为空时不写 `id`。
    fn deliver_sse(&self, message: &PushMessage) -> usize {
        let data = serde_json::to_string(&SseData {
            r#type: message.message_type.as_deref(),
            content: message.message_content.as_deref(),
            event_id: message.event_id.as_deref(),
            timestamp: message.timestamp.map(JsonLong),
        })
        .unwrap_or_default();
        let event_name = message
            .message_type
            .as_deref()
            .map(sanitize_field)
            .filter(|name| !name.trim().is_empty())
            .unwrap_or_else(|| "message".to_owned());
        // 总线上的编号可能带空字符，axum 写 `id` 时会拒绝，一并去掉
        let event_id = message
            .event_id
            .as_deref()
            .map(|id| sanitize_field(id).replace('\0', ""))
            .filter(|id| !id.is_empty());
        let mut registry = self.registry();
        let mut sent = 0;
        let mut dropped = Vec::new();
        for (id, session) in registry
            .sse
            .iter()
            .filter(|(id, s)| selected(message, id, &s.who))
        {
            // 字段顺序同 Java：event、id、data
            let mut event = Event::default().event(&event_name);
            if let Some(event_id) = &event_id {
                event = event.id(event_id);
            }
            let event = event.data(&data);
            if offer(&session.tx, SseOut::Event(event), "sse", &session.who) {
                sent += 1;
            } else {
                dropped.push(id.clone());
            }
        }
        for id in dropped {
            registry.sse.remove(&id);
        }
        sent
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

    fn register_ws(&self, who: Connection) -> (String, mpsc::Receiver<WsOut>) {
        let id = format!("ws:{}", uuid::Uuid::new_v4().simple());
        let (tx, rx) = mpsc::channel(QUEUE_CAPACITY);
        let mut registry = self.registry();
        if who.client_id.is_some() {
            let replaced: Vec<String> = registry
                .ws
                .iter()
                .filter(|(_, s)| same_client(&s.who, &who))
                .map(|(id, _)| id.clone())
                .collect();
            for old in replaced {
                if let Some(session) = registry.ws.remove(&old) {
                    // 队列满时发不出关闭帧：丢弃发送端，连接同样结束
                    let _ = session.tx.try_send(WsOut::Close(4001, "REPLACED"));
                }
            }
        }
        registry.ws.insert(id.clone(), WsSession { who, tx });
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
    r#type: Option<&'a str>,
    content: Option<&'a str>,
}

/// SSE 业务帧的 data，字段顺序同 Java。
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct SseData<'a> {
    r#type: Option<&'a str>,
    content: Option<&'a str>,
    event_id: Option<&'a str>,
    timestamp: Option<JsonLong>,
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

    fn msg(user_type: i16, user_id: Option<i64>, tenant_id: i64) -> PushMessage {
        PushMessage::new(user_type, user_id, tenant_id, "t", "{}".into())
    }

    fn ws(hub: &PushHub, message: PushMessage) -> usize {
        hub.deliver(Kind::WebSocket, &message)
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
        assert_eq!(ws(&hub, msg(2, None, 10)), 1);
        assert!(
            matches!(a.try_recv(), Ok(WsOut::Text(text)) if text == r#"{"type":"t","content":"{}"}"#)
        );
        assert!(b.try_recv().is_err());
        assert_eq!(ws(&hub, msg(2, Some(2), 20)), 1);
        assert_eq!(ws(&hub, msg(2, Some(2), 10)), 0);
        assert_eq!(ws(&hub, msg(1, None, 10)), 0);
    }

    /// 总线消息：指定会话只投该会话且仍校验租户；空租户（Java 忽略租户时）不过滤租户；
    /// 没有用户类型、也没有会话编号时不投递。
    #[test]
    fn bus_messages_follow_java_targeting() {
        let hub = PushHub::new(PushConfig::default(), Vec::new());
        let who = |user_id, tenant_id| Connection {
            user_type: 2,
            user_id,
            tenant_id,
            client_id: None,
        };
        let (a_id, _a) = hub.register_ws(who(1, 10));
        let (_, _b) = hub.register_ws(who(2, 20));
        let targeted = |target: &str, tenant| PushMessage {
            target_id: Some(target.to_owned()),
            user_type: None,
            tenant_id: tenant,
            ..msg(2, None, 0)
        };
        assert_eq!(ws(&hub, targeted(&a_id, Some(10))), 1);
        assert_eq!(ws(&hub, targeted(&a_id, Some(20))), 0);
        assert_eq!(ws(&hub, targeted(&a_id, None)), 1);
        // Tomcat 风格的会话编号不会命中本实例的连接
        assert_eq!(ws(&hub, targeted("1", None)), 0);
        let broadcast = PushMessage {
            tenant_id: None,
            ..msg(2, None, 0)
        };
        assert_eq!(ws(&hub, broadcast.clone()), 2);
        let nobody = PushMessage {
            user_type: None,
            ..broadcast
        };
        assert_eq!(ws(&hub, nobody), 0);

        let (sse_id, mut sse) = hub.register_sse(who(1, 10));
        let to_sse = PushMessage {
            message_type: Some(" ".into()),
            event_id: Some("e\0\r\n1".into()),
            ..targeted(&sse_id, Some(10))
        };
        assert_eq!(hub.deliver(Kind::Sse, &to_sse), 1);
        assert!(matches!(sse.try_recv(), Ok(SseOut::Event(_))));
    }

    /// 总线发送器未启动时发送返回系统错误，本地发送器直接投递。
    #[tokio::test]
    async fn bus_sender_must_be_started() {
        let config = PushConfig {
            websocket_sender: SenderType::Redis,
            ..PushConfig::default()
        };
        let hub = PushHub::new(config, Vec::new());
        assert!(hub.ws_send(2, None, 1, "t", "{}".into()).await.is_err());
        // SSE 未开启：静默成功
        assert_eq!(
            hub.sse_send(2, None, 1, "t", "{}".into()).await.unwrap(),
            None
        );

        let local = PushHub::new(PushConfig::default(), Vec::new());
        let (_, mut rx) = local.register_ws(Connection {
            user_type: 2,
            user_id: 1,
            tenant_id: 1,
            client_id: None,
        });
        local.ws_send(2, None, 1, "t", "{}".into()).await.unwrap();
        assert!(rx.try_recv().is_ok());
        assert!(local.start_senders(&PushBrokers::default()).await.is_ok());
        assert!(matches!(
            local.start_senders(&PushBrokers::default()).await,
            Err(PushSenderError::AlreadyStarted)
        ));
    }

    /// 选择未编入的发送器时启动失败，并列出已编入的发送器。
    #[cfg(not(feature = "ws-redis"))]
    #[tokio::test]
    async fn uncompiled_sender_fails_to_start() {
        let hub = PushHub::new(
            PushConfig {
                websocket_sender: SenderType::Redis,
                ..PushConfig::default()
            },
            Vec::new(),
        );
        let error = hub
            .start_senders(&PushBrokers::default())
            .await
            .unwrap_err();
        assert!(
            matches!(
                error,
                PushSenderError::NotCompiled {
                    sender: "redis",
                    feature: "ws-redis",
                    ..
                }
            ),
            "{error}"
        );
        assert!(error.to_string().contains("可用：local"), "{error}");
    }

    /// 等待下一条 WebSocket 文本帧。
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    async fn next_ws(rx: &mut mpsc::Receiver<WsOut>, millis: u64) -> Option<String> {
        match tokio::time::timeout(Duration::from_millis(millis), rx.recv()).await {
            Ok(Some(WsOut::Text(text))) => Some(text),
            _ => None,
        }
    }

    /// 测试用的 WebSocket、SSE 名称，带随机后缀，与其它运行互不干扰。
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    fn mq_test_names(unique: &str, suffix: &str) -> SenderNames {
        SenderNames::with_prefix(&format!("yudao-it-{unique}-{suffix}"))
    }

    /// 丢弃预热阶段的迟到消息，直到 500ms 内没有新消息。
    #[cfg(feature = "mq-rocketmq")]
    async fn drain<T>(rx: &mut mpsc::Receiver<T>) {
        while let Ok(Some(_)) = tokio::time::timeout(Duration::from_millis(500), rx.recv()).await {}
    }

    /// MQ 发送器的两实例往返：实例 A 发出的 WebSocket、SSE 消息到达实例 B（也回到 A 自己），
    /// 其它租户收不到。返回两个实例，供各 MQ 继续验证。`warm_up` 时先反复发送直到两个实例的
    /// 订阅都已生效（RocketMQ 广播消费者在重平衡完成前拉不到消息），再丢弃预热消息。
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    async fn mq_cluster_round_trip(
        sender: SenderType,
        brokers: &PushBrokers,
        unique: &str,
        warm_up: bool,
    ) -> (PushHub, PushHub, SenderNames, mpsc::Receiver<WsOut>) {
        let names = |suffix: &str| mq_test_names(unique, suffix);
        let config = PushConfig {
            sse_enable: true,
            websocket_sender: sender,
            websocket_names: names("websocket"),
            sse_sender: sender,
            sse_names: names("sse"),
            ..PushConfig::default()
        };
        let a = PushHub::new(config.clone(), Vec::new());
        let b = PushHub::new(config, Vec::new());
        a.start_senders(brokers).await.unwrap();
        b.start_senders(brokers).await.unwrap();
        let who = |user_id, tenant_id| Connection {
            user_type: 2,
            user_id,
            tenant_id,
            client_id: None,
        };
        let (_, mut on_b) = b.register_ws(who(1, 1));
        let (_, mut on_a) = a.register_ws(who(3, 1));
        let (_, mut other_tenant) = a.register_ws(who(2, 2));
        let (_, mut sse_on_b) = b.register_sse(who(1, 1));

        #[cfg(feature = "mq-rocketmq")]
        if warm_up {
            let (mut b_ready, mut a_ready, mut sse_ready) = (false, false, false);
            for _ in 0..90 {
                if !(b_ready && a_ready) {
                    a.ws_send(2, None, 1, "mq-warm", "{}".into()).await.unwrap();
                }
                if !sse_ready {
                    a.sse_send(2, Some(1), 1, "mq-warm", "{}".into())
                        .await
                        .unwrap();
                }
                tokio::time::sleep(Duration::from_millis(1_000)).await;
                b_ready = b_ready || on_b.try_recv().is_ok();
                a_ready = a_ready || on_a.try_recv().is_ok();
                sse_ready = sse_ready || sse_on_b.try_recv().is_ok();
                if b_ready && a_ready && sse_ready {
                    break;
                }
            }
            assert!(b_ready && a_ready && sse_ready, "订阅未在预热时间内生效");
            drain(&mut on_b).await;
            drain(&mut on_a).await;
            drain(&mut other_tenant).await;
            drain(&mut sse_on_b).await;
        }
        #[cfg(not(feature = "mq-rocketmq"))]
        let _ = warm_up;

        a.ws_send(2, None, 1, "mq-test", r#"{"x":1}"#.into())
            .await
            .unwrap();
        let expected = r#"{"type":"mq-test","content":"{\"x\":1}"}"#;
        assert_eq!(next_ws(&mut on_b, 10_000).await.as_deref(), Some(expected));
        assert_eq!(next_ws(&mut on_a, 10_000).await.as_deref(), Some(expected));
        let event_id = a
            .sse_send(2, Some(1), 1, "mq-sse", "{}".into())
            .await
            .unwrap()
            .unwrap();
        assert_eq!(event_id.len(), 32);
        let event = tokio::time::timeout(Duration::from_secs(10), sse_on_b.recv())
            .await
            .unwrap();
        assert!(matches!(event, Some(SseOut::Event(_))));
        assert!(
            next_ws(&mut other_tenant, 300).await.is_none(),
            "其它租户不应收到"
        );
        (a, b, names("websocket"), on_b)
    }

    /// Java 报文（消息体无租户，只有 `tenant-id` 头）注入总线后按头里的租户投递。
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    fn java_ws_payload(text: &str) -> String {
        format!(
            r#"{{"sessionId":null,"userType":2,"userId":null,"messageType":"java-push","messageContent":"{{\"text\":\"{text}\"}}","eventId":"0123456789abcdef0123456789abcdef","tenantId":null,"timestamp":1700000000000}}"#
        )
    }

    #[cfg(feature = "mq-rabbitmq")]
    #[tokio::test(flavor = "multi_thread")]
    #[ignore = "需要 YUDAO_TEST_RABBITMQ_URL 指向本地 RabbitMQ"]
    async fn rabbitmq_sender_spans_instances() {
        use lapin::options::BasicPublishOptions;
        use lapin::types::{AMQPValue, FieldTable, LongString, ShortString};

        let url = std::env::var("YUDAO_TEST_RABBITMQ_URL").unwrap();
        let brokers = PushBrokers {
            rabbitmq_url: Some(url.clone()),
            ..PushBrokers::default()
        };
        let unique = &uuid::Uuid::new_v4().simple().to_string()[..8];
        let (a, _b, names, mut on_b) =
            mq_cluster_round_trip(SenderType::RabbitMq, &brokers, unique, false).await;

        // 按 Spring AMQP 的属性发布 Java 报文
        let connection = lapin::Connection::connect(&url, lapin::ConnectionProperties::default())
            .await
            .unwrap();
        let channel = connection.create_channel().await.unwrap();
        let publish = |payload: String, tenant: Option<&str>| {
            let channel = channel.clone();
            let exchange = names.exchange.clone();
            let mut headers = FieldTable::default();
            headers.insert(
                ShortString::from("__TypeId__"),
                AMQPValue::LongString(LongString::from(Kind::WebSocket.rabbitmq_type_id())),
            );
            if let Some(tenant) = tenant {
                headers.insert(
                    ShortString::from("tenant-id"),
                    AMQPValue::LongString(LongString::from(tenant)),
                );
            }
            async move {
                channel
                    .basic_publish(
                        ShortString::from(exchange.as_str()),
                        ShortString::from(""),
                        BasicPublishOptions::default(),
                        payload.as_bytes(),
                        lapin::BasicProperties::default()
                            .with_content_type(ShortString::from("application/json"))
                            .with_headers(headers),
                    )
                    .await
                    .unwrap()
                    .await
                    .unwrap();
            }
        };
        publish(java_ws_payload("header"), Some("1")).await;
        let text = next_ws(&mut on_b, 10_000).await.unwrap();
        assert!(text.contains("header"), "{text}");
        // 非法报文只记日志，订阅继续
        publish("not json".into(), None).await;
        publish(java_ws_payload("after-bad"), Some("1")).await;
        let text = next_ws(&mut on_b, 10_000).await.unwrap();
        assert!(text.contains("after-bad"), "{text}");
        // 租户头不匹配不投递
        publish(java_ws_payload("tenant-2"), Some("2")).await;
        assert!(next_ws(&mut on_b, 500).await.is_none());

        // Broker 断开全部连接后，订阅与发布都自动恢复
        if let Ok(container) = std::env::var("YUDAO_TEST_RABBITMQ_CONTAINER") {
            let status = std::process::Command::new("docker")
                .args([
                    "exec",
                    &container,
                    "rabbitmqctl",
                    "close_all_connections",
                    "yudao-it",
                ])
                .output()
                .unwrap();
            assert!(status.status.success(), "{status:?}");
            let mut recovered = false;
            for _ in 0..30 {
                tokio::time::sleep(Duration::from_millis(500)).await;
                if a.ws_send(2, Some(1), 1, "mq-test", r#"{"after":"reconnect"}"#.into())
                    .await
                    .is_ok()
                    && let Some(text) = next_ws(&mut on_b, 1_000).await
                {
                    assert!(text.contains("reconnect"), "{text}");
                    recovered = true;
                    break;
                }
            }
            assert!(recovered, "断开后未恢复");
        }
    }

    #[cfg(feature = "mq-kafka")]
    #[tokio::test(flavor = "multi_thread")]
    #[ignore = "需要 YUDAO_TEST_KAFKA_BOOTSTRAP_SERVERS 指向本地 Kafka"]
    async fn kafka_sender_spans_instances() {
        use rskafka::client::partition::{Compression, UnknownTopicHandling};

        let servers = std::env::var("YUDAO_TEST_KAFKA_BOOTSTRAP_SERVERS").unwrap();
        let brokers = PushBrokers {
            kafka_bootstrap_servers: Some(servers.clone()),
            ..PushBrokers::default()
        };
        let unique = &uuid::Uuid::new_v4().simple().to_string()[..8];
        let (_a, _b, names, mut on_b) =
            mq_cluster_round_trip(SenderType::Kafka, &brokers, unique, false).await;

        // 按 Spring Kafka `JsonSerializer` 的头发布 Java 报文
        let client = rskafka::client::ClientBuilder::new(vec![servers])
            .build()
            .await
            .unwrap();
        let partition = client
            .partition_client(names.topic.as_str(), 0, UnknownTopicHandling::Retry)
            .await
            .unwrap();
        let record = |payload: String, tenant: &str| rskafka::record::Record {
            key: None,
            value: Some(payload.into_bytes()),
            headers: [
                (
                    "__TypeId__".to_owned(),
                    Kind::WebSocket.kafka_type_id().as_bytes().to_vec(),
                ),
                ("tenant-id".to_owned(), tenant.as_bytes().to_vec()),
            ]
            .into(),
            timestamp: chrono::Utc::now(),
        };
        partition
            .produce(
                vec![
                    record(java_ws_payload("header"), "1"),
                    record("not json".into(), "1"),
                    record(java_ws_payload("tenant-2"), "2"),
                    record(java_ws_payload("after-bad"), "1"),
                ],
                Compression::NoCompression,
            )
            .await
            .unwrap();
        let text = next_ws(&mut on_b, 10_000).await.unwrap();
        assert!(text.contains("header"), "{text}");
        let text = next_ws(&mut on_b, 10_000).await.unwrap();
        assert!(text.contains("after-bad"), "{text}");
        assert!(next_ws(&mut on_b, 500).await.is_none());
    }

    #[cfg(feature = "mq-rocketmq")]
    #[tokio::test(flavor = "multi_thread")]
    #[ignore = "需要 YUDAO_TEST_ROCKETMQ_NAME_SERVER 指向本地 RocketMQ"]
    async fn rocketmq_sender_spans_instances() {
        use rocketmq_client_rust::{
            ClientRuntime, ClientRuntimeConfig, DefaultMQProducer, TelemetryHandle,
        };
        use rocketmq_model::common::message::message_single::Message;

        let name_server = std::env::var("YUDAO_TEST_ROCKETMQ_NAME_SERVER").unwrap();
        let unique = &uuid::Uuid::new_v4().simple().to_string()[..8];
        // 消费者只在启动和定时刷新路由时发现主题，先在 Broker 上建好
        if let Ok(container) = std::env::var("YUDAO_TEST_ROCKETMQ_BROKER_CONTAINER") {
            let inner = std::env::var("YUDAO_TEST_ROCKETMQ_INNER_NAME_SERVER").unwrap();
            for suffix in ["websocket", "sse"] {
                let topic = mq_test_names(unique, suffix).topic;
                let status = std::process::Command::new("docker")
                    .args([
                        "exec",
                        &container,
                        "sh",
                        "mqadmin",
                        "updateTopic",
                        "-n",
                        &inner,
                    ])
                    .args(["-c", "DefaultCluster", "-t", &topic])
                    .output()
                    .unwrap();
                assert!(status.status.success(), "{status:?}");
            }
        }
        let brokers = PushBrokers {
            rocketmq_name_server: Some(name_server.clone()),
            ..PushBrokers::default()
        };
        let (_a, _b, names, mut on_b) =
            mq_cluster_round_trip(SenderType::RocketMq, &brokers, unique, true).await;

        // 按 Java `TenantRocketMQSendMessageHook` 的用户属性发布 Java 报文
        let context = rocketmq_runtime::RuntimeContext::try_from_current("yudao-it").unwrap();
        let runtime = ClientRuntime::try_new(
            context.service_context("rocketmq-client"),
            ClientRuntimeConfig::default(),
            TelemetryHandle::noop(),
        )
        .unwrap();
        let mut producer = DefaultMQProducer::builder(runtime)
            .producer_group(format!("yudao-it-{unique}-java"))
            .name_server_addr(name_server)
            .build();
        producer.start().await.unwrap();
        for (payload, tenant) in [
            (java_ws_payload("header"), "1"),
            ("not json".to_owned(), "1"),
            (java_ws_payload("tenant-2"), "2"),
            (java_ws_payload("after-bad"), "1"),
        ] {
            let message = Message::builder()
                .topic(names.topic.as_str())
                .body(payload.into_bytes())
                .raw_property("tenant-id", tenant)
                .unwrap()
                .build()
                .unwrap();
            producer.send_with_timeout(message, 3_000).await.unwrap();
        }
        // 并发消费不保证顺序：收齐两条租户 1 的消息，且租户 2 的不到达
        let mut texts = Vec::new();
        while let Some(text) = next_ws(&mut on_b, 10_000).await {
            texts.push(text);
            if texts.len() == 2 {
                break;
            }
        }
        texts.sort();
        assert_eq!(texts.len(), 2, "{texts:?}");
        assert!(texts[0].contains("after-bad"), "{texts:?}");
        assert!(texts[1].contains("header"), "{texts:?}");
        assert!(next_ws(&mut on_b, 1_000).await.is_none());
        producer.shutdown().await;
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
            assert_eq!(ws(&hub, msg(2, None, 1)), 2);
            assert!(fast.try_recv().is_ok());
        }
        // 慢连接积压满：本次只投递给快连接，慢连接从表中移除
        assert_eq!(ws(&hub, msg(2, None, 1)), 1);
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
