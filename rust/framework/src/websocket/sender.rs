//! WebSocket 的连接表与发送入口，对应 Java `WebSocketSessionManager` 与 `WebSocketMessageSender`。

use std::collections::HashMap;
use std::sync::Arc;

use crate::security::LoginUser;
use axum::Router;
use axum::extract::Request;
use axum::http::StatusCode;
use axum::middleware::{Next, from_fn};
use axum::response::IntoResponse;
use axum::routing::any;
use serde::Serialize;
use tokio::sync::mpsc;

use super::handler::{WebSocketMessageListener, ws_upgrade};
use super::message_bus::{BusMessage, Deliver, Kind, Outbound};
use super::{SenderBrokers, SenderError, WebSocketConfig};
use crate::Result;
use crate::security::Access;
use crate::websocket::connection::{Connection, SessionTable};

/// 发给连接的出站消息。
pub(crate) enum WsOut {
    Text(String),
    Close(u16, &'static str),
}

pub(super) struct Inner {
    pub(super) config: WebSocketConfig,
    pub(super) sessions: SessionTable<WsOut>,
    pub(super) listeners: HashMap<&'static str, Arc<dyn WebSocketMessageListener>>,
    outbound: Outbound,
}

/// WebSocket 的连接表与发送入口，server 建一份，注入各模块。
#[derive(Clone)]
pub struct WebSocketMessageSender {
    pub(super) inner: Arc<Inner>,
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
        let router = Access::PERMIT_ALL.apply(
            Router::new()
                .route(&config.path, any(ws_upgrade))
                .with_state(self.clone()),
        );
        // 匿名握手与 LoginUserHandshakeInterceptor 一样直接结束，没有升级也没有 JSON。
        // 已认证的连接仍校验租户状态、租户归属和访问权限。
        router.route_layer(from_fn(|request: Request, next: Next| async move {
            if request.extensions().get::<LoginUser>().is_none() {
                return StatusCode::OK.into_response();
            }
            next.run(request).await
        }))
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::websocket::SenderType;
    use crate::websocket::connection::QUEUE_CAPACITY;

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
