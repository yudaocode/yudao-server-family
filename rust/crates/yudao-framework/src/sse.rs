//! SSE 在线推送（`/infra/sse`），对应 Java `yudao-spring-boot-starter-websocket` 的 `sse` 部分：
//! [`SseMessageSender`] 同时承担 `SseEmitterSessionManager`（本实例的连接表）与
//! `SseMessageSender`（发送入口）。
//!
//! - 默认关闭（`yudao.sse.enable=false`）。首帧 `connected`，业务帧 `id`/`event`/`data`，
//!   按心跳间隔发注释帧 `: ping <毫秒>`，令牌过期时以 `TOKEN_INVALID` 关闭。
//! - 同一用户同一 `clientId` 重复连接时，旧连接以 `REPLACED` 关闭；`clientId` 为空串按未传，
//!   非空且不合法时 400（Java `SseController#connect`）；不带 `clientId` 的连接可以有多条。
//! - 推送必须指定租户，只发给该租户内按用户类型（可选用户编号）匹配的连接；规则见 `websocket`
//!   模块的说明。
//! - 发送器（[`SenderType`]）：`local` 直接投递本实例；`redis`、`kafka`、`rabbitmq`、`rocketmq`
//!   只发布到总线，各实例订阅后投递，报文与 Java 互通（分别由 cargo 特性 `ws-redis`、
//!   `mq-kafka`、`mq-rabbitmq`、`mq-rocketmq` 编入）。
//!
//! 连接生命周期（Rust 的有界策略，Java 只在心跳检查过期）：
//! - 每个连接的发送队列最多 256 条，积压满时断开该连接；断开时从连接表移除。
//! - 每隔 [`SseConfig::credential_check_interval`] 用建立连接时的令牌重新校验：令牌过期、被删除
//!   或不再属于同一用户时发送 `close: TOKEN_INVALID`。数据库暂时不可用时保留连接、记警告。
//! - 连接满 [`SseConfig::emitter_timeout`]（Java `emitter-timeout` 默认 30 分钟）后结束，
//!   由浏览器按 `retry` 重连并重新认证。
//! - 停机（[`SseMessageSender::shutdown`]，server 收到停机信号时调用）：向全部连接发送
//!   `close: SHUTDOWN`（`reconnect=true`）后结束，之后的新连接返回 503，活动连接不拖住优雅停机。

use std::convert::Infallible;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use axum::extract::{Query, State};
use axum::http::{HeaderMap, HeaderValue, StatusCode, Uri, header};
use axum::response::sse::{Event, Sse};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Extension, Router};
use futures_util::Stream;
use serde::{Deserialize, Serialize};
use tokio::sync::mpsc;

use crate::connection::{
    ConnectQuery, Connection, Credential, SessionTable, check_ticker, connection, valid_client_id,
};
use crate::error::global::FORBIDDEN;
use crate::json::JsonLong;
use crate::message_bus::{BusMessage, Deliver, Kind, Outbound};
pub use crate::message_bus::{SenderBrokers, SenderError, SenderNames, SenderType};
use crate::security::{Access, LoginUser, Security};
use crate::web::CommonResult;
use crate::{Error, Result};

/// SSE 配置，对应 Java `yudao.sse.*`。
#[derive(Debug, Clone)]
pub struct SseConfig {
    pub enable: bool,
    pub path: String,
    /// 对应 `yudao.sse.sender-type`，默认 `local`。
    pub sender: SenderType,
    /// 对应 `yudao.sse.sender-kafka` 等的主题、交换机名。
    pub names: SenderNames,
    pub heartbeat_interval: Duration,
    pub retry_interval: Duration,
    /// 连接的最长时长，对应 Java `yudao.sse.emitter-timeout`。
    pub emitter_timeout: Duration,
    /// 长连接重新校验令牌的间隔（Rust 新增，默认与心跳相同）。
    pub credential_check_interval: Duration,
}

impl Default for SseConfig {
    fn default() -> Self {
        Self {
            enable: false,
            path: "/infra/sse".into(),
            sender: SenderType::Local,
            names: SenderNames::sse_default(),
            heartbeat_interval: Duration::from_secs(25),
            retry_interval: Duration::from_secs(5),
            emitter_timeout: Duration::from_secs(30 * 60),
            credential_check_interval: Duration::from_secs(25),
        }
    }
}

/// 发给连接的出站消息。
pub(crate) enum SseOut {
    Event(Event),
    /// 关闭原因与是否建议重连。
    Close(&'static str, bool),
}

struct Inner {
    config: SseConfig,
    sessions: SessionTable<SseOut>,
    outbound: Outbound,
    /// 已停机：不再接受新连接（Java `SseEmitterSessionManager#shutdown`）。
    shutdown: AtomicBool,
}

/// SSE 的连接表与发送入口，server 建一份，注入各模块。
#[derive(Clone)]
pub struct SseMessageSender {
    inner: Arc<Inner>,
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

/// Java `SseEventEncoder#sanitizeField`：去掉回车换行。
fn sanitize_field(value: &str) -> String {
    value
        .chars()
        .filter(|ch| *ch != '\r' && *ch != '\n')
        .collect()
}

impl SseMessageSender {
    pub fn new(config: SseConfig) -> Self {
        Self {
            inner: Arc::new(Inner {
                config,
                sessions: SessionTable::new("sse", "sse"),
                outbound: Outbound::default(),
                shutdown: AtomicBool::new(false),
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

    /// 投递给本实例匹配的连接，返回投递数。发送队列满或已关闭的连接从表中移除。
    ///
    /// Java `SseEventEncoder#encodeMessage`：事件名为空白时用 `message`，事件编号为空时不写 `id`。
    pub(crate) fn deliver(&self, message: &BusMessage) -> usize {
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
        self.inner.sessions.deliver(message, || {
            // 字段顺序同 Java：event、id、data
            let mut event = Event::default().event(&event_name);
            if let Some(event_id) = &event_id {
                event = event.id(event_id);
            }
            SseOut::Event(event.data(&data))
        })
    }

    /// 登记一条连接；同一显式 `clientId` 的旧连接收到 `REPLACED` 关闭事件。已停机时返回 `None`
    /// （Java `SseEmitterSessionManager#register` 返回 false）。
    pub(crate) fn register(&self, who: Connection) -> Option<(String, mpsc::Receiver<SseOut>)> {
        if self.inner.shutdown.load(Ordering::SeqCst) {
            return None;
        }
        let (id, rx) = self
            .inner
            .sessions
            .register(who, || SseOut::Close("REPLACED", false));
        // 登记期间已停机：`shutdown` 可能已清过表，撤回这次登记，避免残留
        if self.inner.shutdown.load(Ordering::SeqCst) {
            self.inner.sessions.remove(&id);
            return None;
        }
        Some((id, rx))
    }

    /// 停机，对应 Java `SseHeartbeatScheduler#stop` → `SseEmitterSessionManager#shutdown`（先于 Web
    /// 服务器的优雅停机执行）：之后的新连接返回 503，向全部连接发送 `close: SHUTDOWN`
    /// （`reconnect=true`）后结束，返回关闭的连接数。可重复调用。
    pub fn shutdown(&self) -> usize {
        self.inner.shutdown.store(true, Ordering::SeqCst);
        let closed = self
            .inner
            .sessions
            .close_all(|| SseOut::Close("SHUTDOWN", true));
        if closed > 0 {
            tracing::info!(closed, "[shutdown] 已关闭 SSE 连接");
        }
        closed
    }
}

/// SSE 未开启时 `send-demo` 等入口的错误，对应 Java `NOT_IMPLEMENTED`。
pub fn disabled() -> Error {
    Error::of(501, "SSE 未开启，请配置 yudao.sse.enable=true")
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
    State(sender): State<SseMessageSender>,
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
    // Java：已停机时 `ResponseEntity.status(SERVICE_UNAVAILABLE).build()`，HTTP 503、空响应体
    let Some((connection_id, rx)) = sender.register(connection(&user, client_id)) else {
        tracing::warn!(user_id = user.id, "[sse_connect] 服务停机中，拒绝新连接");
        return StatusCode::SERVICE_UNAVAILABLE.into_response();
    };
    let config = &sender.inner.config;
    let connected = Connected {
        connection_id: connection_id.clone(),
        heartbeat_interval: config.heartbeat_interval.as_millis(),
        retry_interval: config.retry_interval.as_millis(),
        server_time: crate::time::to_epoch_millis(crate::time::now()),
    };
    let first = Event::default()
        .retry(config.retry_interval)
        .event("connected")
        .data(serde_json::to_string(&connected).unwrap_or_default());
    let stream = sse_stream(
        sender,
        connection_id,
        connection(&user, None),
        credential,
        first,
        rx,
    );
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

struct SseState {
    sender: SseMessageSender,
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
        self.sender.inner.sessions.remove(&self.connection_id);
    }
}

/// `close` 事件的 data，对应 Java `SseEventEncoder#encodeClose`：字段顺序 `reason`、`reconnect`、
/// `message`，文案取 `SseCloseReasonEnum` 的描述（Vue3 `infra/sse` 页面直接展示 `message`）。
fn close_data(reason: &str, reconnect: bool) -> String {
    #[derive(Serialize)]
    struct CloseData<'a> {
        reason: &'a str,
        reconnect: bool,
        message: &'a str,
    }
    let message = match reason {
        "REPLACED" => "同一客户端重新连接，旧连接被替换",
        "CLIENT_CLOSE" => "客户端主动关闭",
        "SHUTDOWN" => "服务端停机，请重连其它节点",
        _ => "访问令牌已失效，请重新登录",
    };
    serde_json::to_string(&CloseData {
        reason,
        reconnect,
        message,
    })
    .unwrap_or_default()
}

fn close_event(reason: &str, reconnect: bool) -> Event {
    Event::default()
        .event("close")
        .data(close_data(reason, reconnect))
}

fn sse_stream(
    sender: SseMessageSender,
    connection_id: String,
    who: Connection,
    credential: Credential,
    first: Event,
    rx: mpsc::Receiver<SseOut>,
) -> impl Stream<Item = std::result::Result<Event, Infallible>> {
    let config = &sender.inner.config;
    let heartbeat = check_ticker(config.heartbeat_interval);
    let check = check_ticker(config.credential_check_interval);
    let deadline = tokio::time::Instant::now() + config.emitter_timeout;
    let state = SseState {
        sender,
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
    State(sender): State<SseMessageSender>,
    Extension(user): Extension<LoginUser>,
    Query(query): Query<CloseQuery>,
) -> Result<CommonResult<bool>> {
    let Some(connection_id) = query.connection_id else {
        return Err(Error::missing_param("connectionId"));
    };
    let mut sessions = sender.inner.sessions.lock();
    let Some(session) = sessions.get(&connection_id) else {
        return Ok(CommonResult::success(Some(false)));
    };
    if session.who.user_type != user.user_type
        || session.who.user_id != user.id
        || session.who.tenant_id != user.tenant_id
    {
        return Err(Error::service(FORBIDDEN));
    }
    if let Some(session) = sessions.remove(&connection_id) {
        let _ = session.tx.try_send(SseOut::Close("CLIENT_CLOSE", false));
    }
    Ok(CommonResult::success(Some(true)))
}

#[cfg(test)]
mod tests {
    use super::*;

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
            Ok(SseOut::Close("REPLACED", false))
        ));
        assert!(first.try_recv().is_err());
        assert_eq!(sender.count(), 3);
    }

    /// `close` 事件的 data 与 Java `SseEventEncoder#encodeClose` 逐字节一致（字段顺序、
    /// `SseCloseReasonEnum` 的 reconnect 与描述）。
    #[test]
    fn close_data_matches_java() {
        let cases = [
            (
                "REPLACED",
                false,
                r#"{"reason":"REPLACED","reconnect":false,"message":"同一客户端重新连接，旧连接被替换"}"#,
            ),
            (
                "CLIENT_CLOSE",
                false,
                r#"{"reason":"CLIENT_CLOSE","reconnect":false,"message":"客户端主动关闭"}"#,
            ),
            (
                "SHUTDOWN",
                true,
                r#"{"reason":"SHUTDOWN","reconnect":true,"message":"服务端停机，请重连其它节点"}"#,
            ),
            (
                "TOKEN_INVALID",
                false,
                r#"{"reason":"TOKEN_INVALID","reconnect":false,"message":"访问令牌已失效，请重新登录"}"#,
            ),
        ];
        for (reason, reconnect, expected) in cases {
            assert_eq!(close_data(reason, reconnect), expected);
        }
    }

    /// 停机：全部连接收到 `SHUTDOWN`（reconnect=true）并移出连接表，之后不再登记新连接。
    #[test]
    fn shutdown_closes_all_and_rejects_new_connections() {
        let sender = enabled();
        let (_, mut first) = sender.register(who(1, 1)).unwrap();
        let (_, mut second) = sender.register(who(2, 2)).unwrap();
        assert_eq!(sender.shutdown(), 2);
        assert_eq!(sender.count(), 0);
        for rx in [&mut first, &mut second] {
            assert!(matches!(rx.try_recv(), Ok(SseOut::Close("SHUTDOWN", true))));
            // 发送端已随连接表移除，处理完关闭事件后连接结束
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
