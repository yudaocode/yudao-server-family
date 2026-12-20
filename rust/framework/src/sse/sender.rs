//! SSE 的连接表与发送入口，对应 Java `SseEmitterSessionManager` 与 `SseMessageSender`。

use std::sync::Arc;

use axum::Router;
use axum::response::sse::Event;
use axum::routing::{get, post};
use tokio::sync::{mpsc, watch};

use super::close_reason::SseCloseReason;
use super::codec::MessageEvent;
use super::handler::{sse_close, sse_connect};
use super::{SenderBrokers, SenderError, SseConfig};
use crate::Result;
use crate::security::Access;
use crate::websocket::connection::{Connection, SessionTable};
use crate::websocket::{BusMessage, Deliver, Kind, Outbound};

/// 发给连接的出站消息。
pub(crate) enum SseOut {
    Event(Event),
    /// 关闭原因与是否建议重连。
    Close(SseCloseReason),
}

pub(super) struct Inner {
    pub(super) config: SseConfig,
    pub(super) sessions: SessionTable<SseOut>,
    outbound: Outbound,
    /// 停机信号（Java `SseEmitterSessionManager#shutdown` 标志）：置位后不再接受新连接，各连接的流
    /// 订阅它，直接发出 `SHUTDOWN`。
    pub(super) shutdown: watch::Sender<bool>,
}

/// SSE 的连接表与发送入口，server 建一份，注入各模块。
#[derive(Clone)]
pub struct SseMessageSender {
    pub(super) inner: Arc<Inner>,
}

impl SseMessageSender {
    pub fn new(config: SseConfig) -> Self {
        Self {
            inner: Arc::new(Inner {
                config,
                sessions: SessionTable::new("sse", "sse"),
                outbound: Outbound::default(),
                shutdown: watch::channel(false).0,
            }),
        }
    }

    pub fn config(&self) -> &SseConfig {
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
                Kind::Sse,
                config.enable,
                config.sender,
                &config.names,
                brokers,
                deliver,
            )
            .await
    }

    /// SSE 发送，对应 `SseSenderApi#sendObject`。SSE 关闭时不发送（Java 同样静默）、返回 `None`。
    /// 只发给 `tenant_id` 租户的连接。返回事件编号。
    pub async fn send(
        &self,
        user_type: i16,
        user_id: Option<i64>,
        tenant_id: i64,
        message_type: &str,
        content: String,
    ) -> Result<Option<String>> {
        let config = &self.inner.config;
        if !config.enable {
            return Ok(None);
        }
        let message = BusMessage::new(user_type, user_id, tenant_id, message_type, content);
        self.inner
            .outbound
            .send(Kind::Sse, config.sender, &message, |message| {
                self.deliver(message)
            })
            .await?;
        Ok(message.event_id)
    }

    /// 在线的 SSE 连接数（测试与监控用）。
    pub fn count(&self) -> usize {
        self.inner.sessions.len()
    }

    /// 根路径下的 `/infra/sse/connect`、`/infra/sse/close`（不带 `/admin-api` 前缀），
    /// 未开启时为空路由。
    pub fn router(&self) -> Router {
        let config = &self.inner.config;
        if !config.enable {
            return Router::new();
        }
        let path = &config.path;
        Access::AUTHENTICATED.apply(
            Router::new()
                .route(&format!("{path}/connect"), get(sse_connect))
                .route(&format!("{path}/close"), post(sse_close))
                .with_state(self.clone()),
        )
    }

    /// 投递给本实例匹配的连接，返回投递数。发送队列满或已关闭的连接从表中移除。帧格式见
    /// [`MessageEvent`]。
    pub(crate) fn deliver(&self, message: &BusMessage) -> usize {
        let encoded = MessageEvent::encode(message);
        self.inner
            .sessions
            .deliver(message, || SseOut::Event(encoded.event()))
    }

    /// 登记一条连接；同一显式 `clientId` 的旧连接收到 `REPLACED` 关闭事件。已停机时返回 `None`
    /// （Java `SseEmitterSessionManager#register` 返回 false）。
    pub(crate) fn register(&self, who: Connection) -> Option<(String, mpsc::Receiver<SseOut>)> {
        if self.is_shutdown() {
            return None;
        }
        let (id, rx) = self
            .inner
            .sessions
            .register(who, || SseOut::Close(SseCloseReason::Replaced));
        // 登记期间已停机：`shutdown` 可能已清过表，撤回这次登记，避免残留
        if self.is_shutdown() {
            self.inner.sessions.remove(&id);
            return None;
        }
        Some((id, rx))
    }

    fn is_shutdown(&self) -> bool {
        *self.inner.shutdown.borrow()
    }

    /// 停机，对应 Java `SseHeartbeatScheduler#stop` → `SseEmitterSessionManager#shutdown`（先于 Web
    /// 服务器的优雅停机执行）：之后的新连接返回 503；清空连接表，各连接的流经停机信号发出
    /// `close: SHUTDOWN`（`reconnect=true`）后结束（送达条件见模块说明）。返回清掉的连接数，
    /// 可重复调用。
    pub fn shutdown(&self) -> usize {
        let closed = {
            // 在连接表锁内先发布停机信号、再清表：被唤醒的流结束时要从表中移除自己，得等这里清完，
            // 返回的数量才是本次清掉的连接数。必须先发布再丢弃发送端，否则正在等待的流可能先因
            // 队列关闭而结束、收不到 SHUTDOWN
            let mut sessions = self.inner.sessions.lock();
            self.inner.shutdown.send_replace(true);
            std::mem::take(&mut *sessions).len()
        };
        if closed > 0 {
            tracing::info!(closed, "[shutdown] 已关闭 SSE 连接");
        }
        closed
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::sse::SenderType;

    fn who(user_id: i64, tenant_id: i64) -> Connection {
        Connection {
            user_type: 2,
            user_id,
            tenant_id,
            client_id: None,
        }
    }

    fn enabled() -> SseMessageSender {
        SseMessageSender::new(SseConfig {
            enable: true,
            ..SseConfig::default()
        })
    }

    /// 事件名为空白、事件编号带空字符与换行的总线消息也能投递给指定连接。
    #[test]
    fn bus_message_targets_connection() {
        let sender = enabled();
        let (sse_id, mut sse) = sender.register(who(1, 10)).unwrap();
        let to_sse = BusMessage {
            target_id: Some(sse_id),
            user_type: None,
            tenant_id: Some(10),
            message_type: Some(" ".into()),
            event_id: Some("e\0\r\n1".into()),
            ..BusMessage::default()
        };
        assert_eq!(sender.deliver(&to_sse), 1);
        assert!(matches!(sse.try_recv(), Ok(SseOut::Event(_))));
    }

    /// SSE 未开启：静默成功，不发送；总线发送器未启动时发送返回系统错误。
    #[tokio::test]
    async fn disabled_is_silent_and_bus_sender_must_be_started() {
        let off = SseMessageSender::new(SseConfig::default());
        assert_eq!(off.send(2, None, 1, "t", "{}".into()).await.unwrap(), None);

        let bus = SseMessageSender::new(SseConfig {
            enable: true,
            sender: SenderType::Redis,
            ..SseConfig::default()
        });
        assert!(bus.send(2, None, 1, "t", "{}".into()).await.is_err());

        let local = enabled();
        let (_, mut rx) = local.register(who(1, 1)).unwrap();
        let event_id = local.send(2, None, 1, "t", "{}".into()).await.unwrap();
        assert_eq!(event_id.map(|id| id.len()), Some(32));
        assert!(matches!(rx.try_recv(), Ok(SseOut::Event(_))));
        assert!(local.start(&SenderBrokers::default()).await.is_ok());
        assert!(matches!(
            local.start(&SenderBrokers::default()).await,
            Err(SenderError::AlreadyStarted)
        ));
    }

    /// 没有 `clientId` 的连接互不替换；显式 `clientId` 只替换同一 ID。
    #[test]
    fn connections_without_client_id_coexist() {
        let sender = enabled();
        let anonymous = who(1, 1);
        let (_, mut first) = sender.register(anonymous.clone()).unwrap();
        let (_, mut second) = sender.register(anonymous.clone()).unwrap();
        let named = Connection {
            client_id: Some("tab-1".into()),
            ..anonymous
        };
        let (_, mut third) = sender.register(named.clone()).unwrap();
        assert!(first.try_recv().is_err());
        assert!(second.try_recv().is_err());
        assert_eq!(sender.count(), 3);
        let (_, _fourth) = sender.register(named).unwrap();
        assert!(matches!(
            third.try_recv(),
            Ok(SseOut::Close(SseCloseReason::Replaced))
        ));
        assert!(first.try_recv().is_err());
        assert_eq!(sender.count(), 3);
    }

    /// 停机：全部连接移出连接表（发送端随之丢弃，`SHUTDOWN` 经停机信号送达，见 `handler` 的用例），
    /// 之后不再登记新连接。
    #[test]
    fn shutdown_closes_all_and_rejects_new_connections() {
        let sender = enabled();
        let (_, mut first) = sender.register(who(1, 1)).unwrap();
        let (_, mut second) = sender.register(who(2, 2)).unwrap();
        assert_eq!(sender.shutdown(), 2);
        assert_eq!(sender.count(), 0);
        for rx in [&mut first, &mut second] {
            assert!(matches!(
                rx.try_recv(),
                Err(mpsc::error::TryRecvError::Disconnected)
            ));
        }
        assert!(sender.register(who(1, 1)).is_none());
        assert_eq!(sender.count(), 0);
        assert_eq!(sender.shutdown(), 0);
    }
}
