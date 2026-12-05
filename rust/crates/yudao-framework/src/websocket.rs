//! WebSocket 在线推送（`/infra/ws`），对应 Java `yudao-spring-boot-starter-websocket`：
//! [`WebSocketMessageSender`] 同时承担 `WebSocketSessionManager`（本实例的连接表）与
//! `WebSocketMessageSender`（发送入口），客户端帧由 [`WebSocketMessageListener`] 处理。
//!
//! - 默认开启。令牌取请求头 `Authorization` 或参数 `token`（访问令牌或刷新令牌），由全局认证层
//!   解析；文本 `ping` 回 `pong`；业务帧是 `{"type", "content"}`，`content` 为 JSON 字符串。
//! - 同一用户同一 `clientId` 重复连接时，旧连接以 4001 `REPLACED` 关闭；`clientId` 不合法时忽略
//!   （Java `LoginUserHandshakeInterceptor`）；不带 `clientId` 的连接可以有多条。
//! - 推送必须指定租户，只发给该租户内按用户类型（可选用户编号）匹配的连接。Java 取
//!   `TenantContextHolder`，忽略租户时为 null 会发给全部租户；Rust 不发起不带租户的广播，
//!   但从总线收到其它实例（如 Java）的空租户消息时与 Java 一样不过滤租户。
//! - 发送器（[`SenderType`]）：`local` 直接投递本实例；`redis`、`kafka`、`rabbitmq`、`rocketmq`
//!   只发布到总线，各实例订阅后投递，报文与 Java 互通（分别由 cargo 特性 `ws-redis`、
//!   `mq-kafka`、`mq-rabbitmq`、`mq-rocketmq` 编入）。
//!
//! 连接生命周期（Rust 的有界策略）：
//! - 每个连接的发送队列最多 256 条，积压满时断开该连接（Java 用 `ConcurrentWebSocketSessionDecorator`
//!   的 5 秒、100 KB 上限断开慢连接）；断开时从连接表移除。
//! - 每隔 [`WebSocketConfig::credential_check_interval`] 用建立连接时的令牌重新校验：令牌过期、
//!   被删除（登出、账号禁用或删除）或不再属于同一用户时，以关闭码 4401 `TOKEN_INVALID` 关闭。
//!   数据库暂时不可用时保留连接、记警告。

use std::collections::HashMap;
use std::sync::Arc;
use std::time::Duration;

use axum::Extension;
use axum::Router;
use axum::extract::ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade};
use axum::extract::{Query, State};
use axum::http::{HeaderMap, StatusCode, Uri};
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use serde::{Deserialize, Serialize};
use tokio::sync::mpsc;

use crate::Result;
pub use crate::connection::Connection;
use crate::connection::{
    ConnectQuery, Credential, SessionTable, check_ticker, connection, valid_client_id,
};
use crate::message_bus::{BusMessage, Deliver, Kind, Outbound};
pub use crate::message_bus::{SenderBrokers, SenderError, SenderNames, SenderType};
use crate::security::{Access, LoginUser, Security};

/// WebSocket 因令牌失效关闭时的关闭码（自定义区间，Java 的 `REPLACED` 为 4001）。
const WS_CLOSE_TOKEN_INVALID: u16 = 4401;

/// WebSocket 配置，对应 Java `yudao.websocket.*`。
#[derive(Debug, Clone)]
pub struct WebSocketConfig {
    pub enable: bool,
    pub path: String,
    /// 对应 `yudao.websocket.sender-type`，默认 `local`。
    pub sender: SenderType,
    /// 对应 `yudao.websocket.sender-kafka` 等的主题、交换机名。
    pub names: SenderNames,
    /// 长连接重新校验令牌的间隔（Rust 新增，默认 25 秒）。
    pub credential_check_interval: Duration,
}

impl Default for WebSocketConfig {
    fn default() -> Self {
        Self {
            enable: true,
            path: "/infra/ws".into(),
            sender: SenderType::Local,
            names: SenderNames::websocket_default(),
            credential_check_interval: Duration::from_secs(25),
        }
    }
}

/// 客户端发来的 WebSocket 业务帧的处理器，对应 Java `WebSocketMessageListener`。
pub trait WebSocketMessageListener: Send + Sync + 'static {
    /// 处理的消息类型。
    fn message_type(&self) -> &'static str;
    /// `content` 是客户端帧里的 JSON 字符串。
    fn on_message(&self, sender: &WebSocketMessageSender, from: &Connection, content: &str);
}

/// 发给连接的出站消息。
pub(crate) enum WsOut {
    Text(String),
    Close(u16, &'static str),
}

struct Inner {
    config: WebSocketConfig,
    sessions: SessionTable<WsOut>,
    listeners: HashMap<&'static str, Arc<dyn WebSocketMessageListener>>,
    outbound: Outbound,
}

/// WebSocket 的连接表与发送入口，server 建一份，注入各模块。
#[derive(Clone)]
pub struct WebSocketMessageSender {
    inner: Arc<Inner>,
}

/// 服务端发给 WebSocket 客户端的帧，字段顺序同 Java `JsonWebSocketMessage`。
#[derive(Serialize)]
struct WsFrame<'a> {
    r#type: Option<&'a str>,
    content: Option<&'a str>,
}

impl WebSocketMessageSender {
    pub fn new(config: WebSocketConfig, listeners: Vec<Arc<dyn WebSocketMessageListener>>) -> Self {
        Self {
            inner: Arc::new(Inner {
                config,
                sessions: SessionTable::new("ws", "websocket"),
                listeners: listeners
                    .into_iter()
                    .map(|l| (l.message_type(), l))
                    .collect(),
                outbound: Outbound::default(),
            }),
        }
    }

    pub fn config(&self) -> &WebSocketConfig {
        &self.inner.config
    }

    /// 按配置连接总线发送器并订阅，本地发送器与未开启时不需要。只能调用一次；发送器不是
    /// `local` 时，调用前的发送返回系统错误。
    pub async fn start(&self, brokers: &SenderBrokers) -> std::result::Result<(), SenderError> {
        let config = &self.inner.config;
        let sender = self.clone();
        let deliver: Deliver = Arc::new(move |message| sender.deliver(message));
        self.inner
            .outbound
            .start(
                Kind::WebSocket,
                config.enable,
                config.sender,
                &config.names,
                brokers,
                deliver,
            )
            .await
    }

    /// WebSocket 发送，对应 `WebSocketSenderApi#sendObject`：`content` 为 JSON 字符串。只发给
    /// `tenant_id` 租户的连接。WebSocket 关闭时不发送。总线发布失败时返回系统错误（Java Redis、
    /// RabbitMQ、RocketMQ 发送器同样抛出；Kafka 只记日志）。
    pub async fn send(
        &self,
        user_type: i16,
        user_id: Option<i64>,
        tenant_id: i64,
        message_type: &str,
        content: String,
    ) -> Result<()> {
        let config = &self.inner.config;
        if !config.enable {
            return Ok(());
        }
        let message = BusMessage::new(user_type, user_id, tenant_id, message_type, content);
        self.inner
            .outbound
            .send(Kind::WebSocket, config.sender, &message, |message| {
                self.deliver(message)
            })
            .await
    }

    /// 在线的 WebSocket 连接数（测试与监控用）。
    pub fn count(&self) -> usize {
        self.inner.sessions.len()
    }

    /// 根路径下的 `/infra/ws`（不带 `/admin-api` 前缀），未开启时为空路由。
    pub fn router(&self) -> Router {
        let config = &self.inner.config;
        if !config.enable {
            return Router::new();
        }
        Access::PERMIT_ALL.apply(
            Router::new()
                .route(&config.path, get(ws_upgrade))
                .with_state(self.clone()),
        )
    }

    /// 投递给本实例匹配的连接，返回投递数。发送队列满或已关闭的连接从表中移除。
    pub(crate) fn deliver(&self, message: &BusMessage) -> usize {
        // Java `JsonWebSocketMessage`
        let frame = serde_json::to_string(&WsFrame {
            r#type: message.message_type.as_deref(),
            content: message.message_content.as_deref(),
        })
        .unwrap_or_default();
        self.inner
            .sessions
            .deliver(message, || WsOut::Text(frame.clone()))
    }

    /// 登记一条连接；同一显式 `clientId` 的旧连接以 4001 `REPLACED` 关闭。
    pub(crate) fn register(&self, who: Connection) -> (String, mpsc::Receiver<WsOut>) {
        self.inner
            .sessions
            .register(who, || WsOut::Close(4001, "REPLACED"))
    }
}

/// 握手：没有登录用户时拒绝（Java 拦截器返回 false）。
async fn ws_upgrade(
    State(sender): State<WebSocketMessageSender>,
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
    upgrade.on_upgrade(move |socket| run_ws(sender, who, credential, socket))
}

#[derive(Deserialize)]
struct ClientFrame {
    r#type: Option<String>,
    content: Option<String>,
}

async fn run_ws(
    sender: WebSocketMessageSender,
    who: Connection,
    credential: Credential,
    mut socket: WebSocket,
) {
    let (id, mut rx) = sender.register(who.clone());
    let mut check = check_ticker(sender.inner.config.credential_check_interval);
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
                        dispatch(&sender, &who, text);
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
    sender.inner.sessions.remove(&id);
}

/// 按 `type` 分发；JSON 不合法、类型为空或未知时只记日志（Java 同样不回帧）。
fn dispatch(sender: &WebSocketMessageSender, who: &Connection, text: &str) {
    let Ok(frame) = serde_json::from_str::<ClientFrame>(text) else {
        tracing::warn!(text, "[WebSocket] 消息不是合法的 JSON");
        return;
    };
    let Some(message_type) = frame.r#type.filter(|t| !t.is_empty()) else {
        tracing::warn!(text, "[WebSocket] 消息类型为空");
        return;
    };
    match sender.inner.listeners.get(message_type.as_str()) {
        Some(listener) => {
            listener.on_message(sender, who, frame.content.as_deref().unwrap_or_default())
        }
        None => tracing::warn!(message_type, "[WebSocket] 没有对应的消息监听器"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::connection::QUEUE_CAPACITY;

    fn msg(user_type: i16, user_id: Option<i64>, tenant_id: i64) -> BusMessage {
        BusMessage::new(user_type, user_id, tenant_id, "t", "{}".into())
    }

    fn who(user_id: i64, tenant_id: i64) -> Connection {
        Connection {
            user_type: 2,
            user_id,
            tenant_id,
            client_id: None,
        }
    }

    fn sender() -> WebSocketMessageSender {
        WebSocketMessageSender::new(WebSocketConfig::default(), Vec::new())
    }

    #[test]
    fn send_filters_by_user_and_tenant() {
        let sender = sender();
        let (_, mut a) = sender.register(who(1, 10));
        let (_, mut b) = sender.register(who(2, 20));
        assert_eq!(sender.deliver(&msg(2, None, 10)), 1);
        assert!(
            matches!(a.try_recv(), Ok(WsOut::Text(text)) if text == r#"{"type":"t","content":"{}"}"#)
        );
        assert!(b.try_recv().is_err());
        assert_eq!(sender.deliver(&msg(2, Some(2), 20)), 1);
        assert_eq!(sender.deliver(&msg(2, Some(2), 10)), 0);
        assert_eq!(sender.deliver(&msg(1, None, 10)), 0);
    }

    /// 总线消息：指定会话只投该会话且仍校验租户；空租户（Java 忽略租户时）不过滤租户；
    /// 没有用户类型、也没有会话编号时不投递。
    #[test]
    fn bus_messages_follow_java_targeting() {
        let sender = sender();
        let (a_id, _a) = sender.register(who(1, 10));
        let (_, _b) = sender.register(who(2, 20));
        let targeted = |target: &str, tenant| BusMessage {
            target_id: Some(target.to_owned()),
            user_type: None,
            tenant_id: tenant,
            ..msg(2, None, 0)
        };
        assert_eq!(sender.deliver(&targeted(&a_id, Some(10))), 1);
        assert_eq!(sender.deliver(&targeted(&a_id, Some(20))), 0);
        assert_eq!(sender.deliver(&targeted(&a_id, None)), 1);
        // Tomcat 风格的会话编号不会命中本实例的连接
        assert_eq!(sender.deliver(&targeted("1", None)), 0);
        let broadcast = BusMessage {
            tenant_id: None,
            ..msg(2, None, 0)
        };
        assert_eq!(sender.deliver(&broadcast), 2);
        let nobody = BusMessage {
            user_type: None,
            ..broadcast
        };
        assert_eq!(sender.deliver(&nobody), 0);
    }

    /// 总线发送器未启动时发送返回系统错误，本地发送器直接投递。
    #[tokio::test]
    async fn bus_sender_must_be_started() {
        let config = WebSocketConfig {
            sender: SenderType::Redis,
            ..WebSocketConfig::default()
        };
        let sender = WebSocketMessageSender::new(config, Vec::new());
        assert!(sender.send(2, None, 1, "t", "{}".into()).await.is_err());

        let local = self::sender();
        let (_, mut rx) = local.register(who(1, 1));
        local.send(2, None, 1, "t", "{}".into()).await.unwrap();
        assert!(rx.try_recv().is_ok());
        assert!(local.start(&SenderBrokers::default()).await.is_ok());
        assert!(matches!(
            local.start(&SenderBrokers::default()).await,
            Err(SenderError::AlreadyStarted)
        ));
    }

    /// 选择未编入的发送器时启动失败，并列出已编入的发送器。
    #[cfg(not(feature = "ws-redis"))]
    #[tokio::test]
    async fn uncompiled_sender_fails_to_start() {
        let sender = WebSocketMessageSender::new(
            WebSocketConfig {
                sender: SenderType::Redis,
                ..WebSocketConfig::default()
            },
            Vec::new(),
        );
        let error = sender.start(&SenderBrokers::default()).await.unwrap_err();
        assert!(
            matches!(
                error,
                SenderError::NotCompiled {
                    sender: "redis",
                    feature: "ws-redis",
                    ..
                }
            ),
            "{error}"
        );
        assert!(error.to_string().contains("可用：local"), "{error}");
    }

    #[test]
    fn slow_connection_is_dropped_when_queue_is_full() {
        let sender = sender();
        let (_, mut slow) = sender.register(who(1, 1));
        let (_, mut fast) = sender.register(who(2, 1));
        for _ in 0..QUEUE_CAPACITY {
            assert_eq!(sender.deliver(&msg(2, None, 1)), 2);
            assert!(fast.try_recv().is_ok());
        }
        // 慢连接积压满：本次只投递给快连接，慢连接从表中移除
        assert_eq!(sender.deliver(&msg(2, None, 1)), 1);
        assert_eq!(sender.count(), 1);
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
        let sender = sender();
        let named = Connection {
            client_id: Some("c".into()),
            ..who(1, 1)
        };
        let (_, mut old) = sender.register(named.clone());
        let (_, _new) = sender.register(named);
        assert!(matches!(old.try_recv(), Ok(WsOut::Close(4001, "REPLACED"))));
        assert_eq!(sender.count(), 1);
    }

    /// 没有 `clientId` 的连接互不替换。
    #[test]
    fn connections_without_client_id_coexist() {
        let sender = sender();
        let (_, mut first) = sender.register(who(1, 1));
        let (_, _second) = sender.register(who(1, 1));
        assert!(first.try_recv().is_err());
        assert_eq!(sender.count(), 2);
    }
}
