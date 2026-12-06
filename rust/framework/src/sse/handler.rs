//! SSE 连接与关闭端点、每条连接的事件流，对应 Java `SseController` 与 `SseHeartbeatScheduler`。

use std::convert::Infallible;

use axum::Extension;
use axum::extract::{Query, State};
use axum::http::{HeaderMap, HeaderValue, StatusCode, Uri, header};
use axum::response::sse::{Event, Sse};
use axum::response::{IntoResponse, Response};
use futures_util::Stream;
use serde::{Deserialize, Serialize};
use tokio::sync::{mpsc, watch};

use super::codec::close_event;
use super::sender::{SseMessageSender, SseOut};
use crate::connection::{
    ConnectQuery, Connection, Credential, check_ticker, connection, valid_client_id,
};
use crate::error::global::FORBIDDEN;
use crate::security::{LoginUser, Security};
use crate::web::CommonResult;
use crate::{Error, Result};

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Connected {
    connection_id: String,
    heartbeat_interval: u128,
    retry_interval: u128,
    server_time: i64,
}

/// `GET {path}/connect`：认证层已保证登录。
pub(super) async fn sse_connect(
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
        server_time: crate::util::time::to_epoch_millis(crate::util::time::now()),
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
    stop: watch::Receiver<bool>,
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

/// 等到停机信号置位。发送端在 `Inner` 里，与流同生命周期；万一被丢弃也不当作停机。
async fn stopped(stop: &mut watch::Receiver<bool>) {
    if stop.wait_for(|stopped| *stopped).await.is_err() {
        std::future::pending::<()>().await;
    }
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
    let stop = sender.inner.shutdown.subscribe();
    let state = SseState {
        sender,
        connection_id,
        who,
        credential,
        first: Some(first),
        rx,
        stop,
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
            // 按顺序选：停机优先于队列里尚未发出的消息；几个定时分支各自很少就绪，排在队列前面
            // 也不会挤占消息，队列持续有消息时它们仍能按时执行
            let event = tokio::select! {
                biased;
                () = stopped(&mut state.stop) => {
                    state.done = true;
                    close_event("SHUTDOWN", true)
                }
                _ = state.check.tick() => {
                    // 复核可能在等数据库：与停机信号一起等，停机时放弃这次复核
                    let valid = tokio::select! {
                        biased;
                        () = stopped(&mut state.stop) => None,
                        valid = state.credential.still_valid(&state.who) => Some(valid),
                    };
                    let Some(valid) = valid else {
                        state.done = true;
                        return Some((Ok(close_event("SHUTDOWN", true)), state));
                    };
                    if valid {
                        continue;
                    }
                    state.done = true;
                    close_event("TOKEN_INVALID", false)
                }
                _ = state.heartbeat.tick() => {
                    let millis = crate::util::time::to_epoch_millis(crate::util::time::now());
                    Event::default().comment(format!("ping {millis}"))
                }
                // Java emitter 超时：直接结束，浏览器按 retry 重连并重新认证
                _ = tokio::time::sleep_until(state.deadline) => return None,
                out = state.rx.recv() => match out {
                    Some(SseOut::Event(event)) => event,
                    Some(SseOut::Close(reason, reconnect)) => {
                        state.done = true;
                        close_event(reason, reconnect)
                    }
                    None => return None,
                },
            };
            return Some((Ok(event), state));
        }
    })
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct CloseQuery {
    connection_id: Option<String>,
}

/// `POST {path}/close`：只能关闭本人的连接。
pub(super) async fn sse_close(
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
    use std::sync::Arc;
    use std::time::Duration;

    use http_body_util::BodyExt;

    use super::*;
    use crate::security::{BoxFuture, SecurityBackend};
    use crate::sse::SseConfig;
    use crate::sse::codec::close_data;
    use crate::websocket::BusMessage;

    fn enabled() -> SseMessageSender {
        SseMessageSender::new(SseConfig {
            enable: true,
            ..SseConfig::default()
        })
    }

    /// 凭据复核一直不返回的后端（模拟查库等锁）：开始复核时通知测试。
    struct StuckCheck(Arc<tokio::sync::Notify>);

    impl SecurityBackend for StuckCheck {
        fn check_access_token<'a>(&'a self, _token: &'a str) -> BoxFuture<'a, Result<LoginUser>> {
            Box::pin(async move {
                self.0.notify_one();
                std::future::pending().await
            })
        }

        fn has_any_permissions<'a>(
            &'a self,
            _user: &'a LoginUser,
            _tenant_id: Option<i64>,
            _permissions: &'a [&'a str],
        ) -> BoxFuture<'a, Result<bool>> {
            Box::pin(async { Ok(true) })
        }

        fn valid_tenant(&self, _tenant_id: i64) -> BoxFuture<'_, Result<()>> {
            Box::pin(async { Ok(()) })
        }
    }

    const CONNECTED: &str = "event: connected\ndata: {}\n\n";

    /// 与 `sse_connect` 相同地登记连接并建流，返回连接编号与 SSE 响应体。
    fn open(sender: &SseMessageSender, security: Option<Security>) -> (String, axum::body::Body) {
        let user = LoginUser {
            id: 1,
            user_type: 2,
            tenant_id: 1,
            scopes: Vec::new(),
            expires_time: crate::util::time::now() + chrono::Duration::hours(1),
            info: Vec::new(),
            visit_tenant_id: None,
        };
        let uri: Uri = "/infra/sse/connect?token=t".parse().unwrap();
        let credential = Credential::new(security.map(Extension), &HeaderMap::new(), &uri, &user);
        let (id, rx) = sender.register(connection(&user, None)).unwrap();
        let first = Event::default().event("connected").data("{}");
        let stream = sse_stream(
            sender.clone(),
            id.clone(),
            connection(&user, None),
            credential,
            first,
            rx,
        );
        (id, Sse::new(stream).into_response().into_body())
    }

    /// 读完响应体（流结束），3 秒内未结束则失败。
    async fn read_to_end(body: axum::body::Body) -> String {
        let collected = tokio::time::timeout(Duration::from_secs(3), body.collect())
            .await
            .expect("3 秒内流未结束")
            .unwrap();
        String::from_utf8(collected.to_bytes().to_vec()).unwrap()
    }

    fn shutdown_frame() -> String {
        format!("event: close\ndata: {}\n\n", close_data("SHUTDOWN", true))
    }

    /// 停机时凭据复核正在等待：放弃复核，发出 `SHUTDOWN` 后结束。
    #[tokio::test]
    async fn shutdown_interrupts_pending_credential_check() {
        let sender = SseMessageSender::new(SseConfig {
            enable: true,
            credential_check_interval: Duration::from_millis(20),
            ..SseConfig::default()
        });
        let started = Arc::new(tokio::sync::Notify::new());
        let (_, body) = open(&sender, Some(Security::new(StuckCheck(started.clone()))));
        let read = tokio::spawn(read_to_end(body));
        tokio::time::timeout(Duration::from_secs(3), started.notified())
            .await
            .expect("3 秒内未开始复核凭据");
        assert_eq!(sender.shutdown(), 1);
        assert_eq!(
            read.await.unwrap(),
            format!("{CONNECTED}{}", shutdown_frame())
        );
    }

    /// 多线程运行时上停机：各连接的流在其它工作线程上被唤醒并结束（结束时会从连接表移除自己），
    /// 每条都收到 `SHUTDOWN` 后结束，返回的数量等于停机前在线的连接数。重复多轮。
    #[tokio::test(flavor = "multi_thread", worker_threads = 4)]
    async fn shutdown_on_multi_thread_runtime_closes_every_stream_once() {
        for _ in 0..50 {
            let sender = enabled();
            let readers: Vec<_> = (0..8)
                .map(|_| tokio::spawn(read_to_end(open(&sender, None).1)))
                .collect();
            tokio::time::sleep(Duration::from_millis(5)).await;
            assert_eq!(sender.shutdown(), 8);
            for reader in readers {
                assert_eq!(
                    reader.await.unwrap(),
                    format!("{CONNECTED}{}", shutdown_frame())
                );
            }
            assert_eq!(sender.count(), 0);
        }
    }

    /// 停机时发送队列已满：不再发出排队的消息，直接发出 `SHUTDOWN` 后结束。
    #[tokio::test]
    async fn shutdown_goes_ahead_of_a_full_queue() {
        let sender = enabled();
        let (id, body) = open(&sender, None);
        let message = BusMessage {
            target_id: Some(id),
            tenant_id: Some(1),
            message_type: Some("queued".into()),
            ..BusMessage::default()
        };
        for _ in 0..crate::connection::QUEUE_CAPACITY {
            assert_eq!(sender.deliver(&message), 1);
        }
        assert_eq!(sender.shutdown(), 1);
        assert_eq!(
            read_to_end(body).await,
            format!("{CONNECTED}{}", shutdown_frame())
        );
    }
}
