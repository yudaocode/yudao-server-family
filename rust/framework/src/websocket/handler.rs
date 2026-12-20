//! WebSocket 握手、连接循环与客户端帧分发，对应 Java `LoginUserHandshakeInterceptor`、
//! `JsonWebSocketMessageHandler` 与 `WebSocketMessageListener`。

use axum::Extension;
use axum::extract::ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade};
use axum::extract::{Query, State};
use axum::http::{HeaderMap, StatusCode, Uri};
use axum::response::{IntoResponse, Response};
use serde::Deserialize;

use super::sender::{WebSocketMessageSender, WsOut};
use crate::security::{LoginUser, Security};
use crate::websocket::connection::{
    ConnectQuery, Connection, Credential, check_ticker, connection, valid_client_id,
};

/// WebSocket 因令牌失效关闭时的关闭码（自定义区间，Java 的 `REPLACED` 为 4001）。
const WS_CLOSE_TOKEN_INVALID: u16 = 4401;

/// 客户端发来的 WebSocket 业务帧的处理器，对应 Java `WebSocketMessageListener`。
pub trait WebSocketMessageListener: Send + Sync + 'static {
    /// 处理的消息类型。
    fn message_type(&self) -> &'static str;
    /// `content` 是客户端帧里的 JSON 字符串。
    fn on_message(&self, sender: &WebSocketMessageSender, from: &Connection, content: &str);
}

/// 握手：没有登录用户时拒绝（Java 拦截器返回 false）。
pub(super) async fn ws_upgrade(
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
