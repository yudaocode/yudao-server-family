//! WebSocket 与 SSE 共用的长连接工具（私有模块）：连接身份、会话表、投递规则、凭据重新校验。
//!
//! 协议相关的会话类型、握手与帧格式留在 `websocket`、`sse`；这里只放与协议无关的部分。

use std::collections::HashMap;
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;

use axum::Extension;
use axum::http::{HeaderMap, Uri};
use chrono::NaiveDateTime;
use serde::Deserialize;
use tokio::sync::mpsc;

use crate::Error;
use crate::message_bus::BusMessage;
use crate::security::{LoginUser, Security, bearer_token};

/// 每个连接的发送队列长度。
pub(crate) const QUEUE_CAPACITY: usize = 256;

/// 一条在线连接的身份。
#[derive(Debug, Clone)]
pub struct Connection {
    pub user_type: i16,
    pub user_id: i64,
    pub tenant_id: i64,
    pub client_id: Option<String>,
}

/// `clientId` 只允许 `^[A-Za-z0-9_-]{1,64}$`。
pub(crate) fn valid_client_id(client_id: &str) -> bool {
    (1..=64).contains(&client_id.len())
        && client_id
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_' || byte == b'-')
}

/// 同一用户、同一显式 `clientId`。没有 `clientId` 的连接互不替换（Java `SseEmitterSessionManager`、
/// `WebSocketSessionManager` 只按非空 `clientId` 查重）。
pub(crate) fn same_client(a: &Connection, b: &Connection) -> bool {
    a.client_id.is_some()
        && a.user_type == b.user_type
        && a.user_id == b.user_id
        && a.tenant_id == b.tenant_id
        && a.client_id == b.client_id
}

/// 消息是否投给这个连接：消息带租户时只投该租户；指定会话编号时只投该会话，否则按用户类型与
/// 用户编号（规则同 Java `AbstractWebSocketMessageSender#getSessionList`、
/// `SseMessageSender#getConnectionList`）。
pub(crate) fn selected(message: &BusMessage, id: &str, who: &Connection) -> bool {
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

/// 投递到一个连接的队列。队列满（慢连接）或已关闭时返回 `false`，由调用方从连接表移除；
/// 移除后发送端被丢弃，连接处理完已排队的消息后结束。
pub(crate) fn offer<T>(tx: &mpsc::Sender<T>, item: T, kind: &str, who: &Connection) -> bool {
    match tx.try_send(item) {
        Ok(()) => true,
        Err(mpsc::error::TrySendError::Full(_)) => {
            tracing::warn!(
                kind,
                user_id = who.user_id,
                tenant_id = who.tenant_id,
                capacity = QUEUE_CAPACITY,
                "[connection] 发送队列已满，断开慢连接"
            );
            false
        }
        Err(mpsc::error::TrySendError::Closed(_)) => false,
    }
}

/// 一条会话：连接身份与它的发送队列。`O` 是协议自己的出站消息。
pub(crate) struct Session<O> {
    pub(crate) who: Connection,
    pub(crate) tx: mpsc::Sender<O>,
}

/// 会话表。键是本实例生成的随机编号（WebSocket `ws:` 前缀、SSE `sse:` 前缀），总线上其它实例的
/// 会话编号（如 Tomcat 的十六进制自增编号）不会与之相同。
pub(crate) struct SessionTable<O> {
    prefix: &'static str,
    kind: &'static str,
    sessions: Mutex<HashMap<String, Session<O>>>,
}

impl<O> SessionTable<O> {
    /// `prefix` 是会话编号前缀，`kind` 用于日志。
    pub(crate) fn new(prefix: &'static str, kind: &'static str) -> Self {
        Self {
            prefix,
            kind,
            sessions: Mutex::default(),
        }
    }

    /// 锁内只做表操作，不会 panic；中毒时沿用里面的数据。
    pub(crate) fn lock(&self) -> MutexGuard<'_, HashMap<String, Session<O>>> {
        self.sessions
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// 登记一条连接。同一显式 `clientId` 的旧连接被移除并收到 `replaced()`；队列满时发不出
    /// 关闭消息：丢弃发送端，连接同样结束。没有 `clientId` 的连接不会替换任何连接，直接登记，
    /// 不在锁内扫描整张表。
    pub(crate) fn register(
        &self,
        who: Connection,
        replaced: impl Fn() -> O,
    ) -> (String, mpsc::Receiver<O>) {
        let id = format!("{}:{}", self.prefix, uuid::Uuid::new_v4().simple());
        let (tx, rx) = mpsc::channel(QUEUE_CAPACITY);
        let mut sessions = self.lock();
        if who.client_id.is_some() {
            let old: Vec<String> = sessions
                .iter()
                .filter(|(_, s)| same_client(&s.who, &who))
                .map(|(id, _)| id.clone())
                .collect();
            for old in old {
                if let Some(session) = sessions.remove(&old) {
                    let _ = session.tx.try_send(replaced());
                }
            }
        }
        sessions.insert(id.clone(), Session { who, tx });
        (id, rx)
    }

    pub(crate) fn remove(&self, id: &str) {
        self.lock().remove(id);
    }

    pub(crate) fn len(&self) -> usize {
        self.lock().len()
    }

    /// 移除全部连接，每条连接先收到 `make()`，返回移除数。队列满时发不出：丢弃发送端，连接
    /// 处理完已排队的消息后同样结束。
    pub(crate) fn close_all(&self, make: impl Fn() -> O) -> usize {
        let sessions = std::mem::take(&mut *self.lock());
        for session in sessions.values() {
            let _ = session.tx.try_send(make());
        }
        sessions.len()
    }

    /// 投递给本表中匹配消息的连接，返回投递数。发送队列满或已关闭的连接从表中移除。
    pub(crate) fn deliver(&self, message: &BusMessage, make: impl Fn() -> O) -> usize {
        let mut sessions = self.lock();
        let mut sent = 0;
        let mut dropped = Vec::new();
        for (id, session) in sessions
            .iter()
            .filter(|(id, s)| selected(message, id, &s.who))
        {
            if offer(&session.tx, make(), self.kind, &session.who) {
                sent += 1;
            } else {
                dropped.push(id.clone());
            }
        }
        for id in dropped {
            sessions.remove(&id);
        }
        sent
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ConnectQuery {
    pub(crate) client_id: Option<String>,
}

pub(crate) fn connection(user: &LoginUser, client_id: Option<String>) -> Connection {
    Connection {
        user_type: user.user_type,
        user_id: user.id,
        tenant_id: user.tenant_id,
        client_id,
    }
}

/// 建立连接时的凭据，心跳时用来重新校验。
pub(crate) struct Credential {
    security: Option<Security>,
    token: Option<String>,
    expires_time: NaiveDateTime,
}

impl Credential {
    pub(crate) fn new(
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
    pub(crate) async fn still_valid(&self, who: &Connection) -> bool {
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
                tracing::warn!(%error, user_id = who.user_id, "[connection] 重新校验令牌失败，保留连接");
                true
            }
        }
    }
}

pub(crate) fn check_ticker(period: Duration) -> tokio::time::Interval {
    let mut ticker = tokio::time::interval_at(tokio::time::Instant::now() + period, period);
    ticker.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    ticker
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
}
