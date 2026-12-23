//! WebSocket 握手、连接循环与客户端帧分发，对应 Java `LoginUserHandshakeInterceptor`、
//! `JsonWebSocketMessageHandler` 与 `WebSocketMessageListener`。

use crate::web::RequestParams;
use axum::Extension;
use axum::extract::State;
use axum::extract::ws::rejection::WebSocketUpgradeRejection;
use axum::extract::ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade};
use axum::http::header;
use axum::http::{HeaderMap, StatusCode, Uri};
use axum::response::{IntoResponse, Response};
use serde::Deserialize;

use super::sender::{WebSocketMessageSender, WsOut};
use crate::security::{LoginUser, Security};
use crate::websocket::connection::{
    Connection, Credential, check_ticker, connection, valid_client_id,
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

/// 通过认证和租户校验后处理握手。
pub(super) async fn ws_upgrade(
    State(sender): State<WebSocketMessageSender>,
    Extension(user): Extension<LoginUser>,
    security: Option<Extension<Security>>,
    headers: HeaderMap,
    uri: Uri,
    query: RequestParams,
    upgrade: Result<WebSocketUpgrade, WebSocketUpgradeRejection>,
) -> Response {
    let upgrade = match upgrade {
        Ok(upgrade) => upgrade,
        Err(error) => return rejected_handshake(error, &headers),
    };
    // LoginUserHandshakeInterceptor 使用 getParameter，取同名参数第一个。
    let client_id = query
        .all("clientId")
        .first()
        .filter(|id| valid_client_id(id))
        .map(|id| (*id).to_owned());
    let who = connection(&user, client_id);
    let credential = Credential::new(security, &headers, &uri, &user);
    // Tomcat 按 UTF-16 码元限制文本，UTF-8 最多每个码元 3 字节。
    upgrade
        .max_message_size(TEXT_LIMIT * 3)
        .on_upgrade(move |socket| run_ws(sender, who, credential, socket))
}

/// Spring AbstractHandshakeHandler 返回 HTTP 状态和原始响应体，不写 JSON 或 Content-Type。多项不满足时取
/// Upgrade、Connection、Key、Version 里的第一项；Axum 先查 Connection，Version 也先于 Key，按请求头换回。
fn rejected_handshake(error: WebSocketUpgradeRejection, headers: &HeaderMap) -> Response {
    use WebSocketUpgradeRejection as Rejection;
    let to_websocket = headers
        .get(header::UPGRADE)
        .is_some_and(|value| value.as_bytes().eq_ignore_ascii_case(b"websocket"));
    let has_key = headers.contains_key(header::SEC_WEBSOCKET_KEY);
    let mut response = StatusCode::BAD_REQUEST.into_response();
    match error {
        Rejection::MethodNotGet(_) | Rejection::MethodNotConnect(_) => {
            *response.status_mut() = StatusCode::METHOD_NOT_ALLOWED;
            response.headers_mut().insert(
                header::ALLOW,
                axum::http::HeaderValue::from_static("GET,CONNECT"),
            );
        }
        Rejection::InvalidConnectionHeader(_) if to_websocket => {
            *response.body_mut() = axum::body::Body::from("\"Connection\" must be \"upgrade\".")
        }
        Rejection::InvalidConnectionHeader(_) | Rejection::InvalidUpgradeHeader(_) => {
            *response.body_mut() = axum::body::Body::from("Can \"Upgrade\" only to \"WebSocket\".")
        }
        Rejection::InvalidWebSocketVersionHeader(_) if has_key => {
            *response.status_mut() = StatusCode::UPGRADE_REQUIRED;
            response.headers_mut().insert(
                header::SEC_WEBSOCKET_VERSION,
                axum::http::HeaderValue::from_static("13"),
            );
        }
        Rejection::InvalidWebSocketVersionHeader(_) | Rejection::WebSocketKeyHeaderMissing(_) => {}
        other => return other.into_response(),
    }
    response
}

const TEXT_LIMIT: usize = 8192;
const TOO_BIG: &str = "The decoded text message was too big for the output buffer and the endpoint does not support partial messages";
const INVALID_UTF8: &str = "A WebSocket text frame was received that could not be decoded to UTF-8 because it contained invalid byte sequences";

fn close(code: u16, reason: &'static str) -> Message {
    Message::Close(Some(CloseFrame {
        code,
        reason: reason.into(),
    }))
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
                let message=match incoming{
                    None=>break,
                    Some(Ok(message))=>message,
                    Some(Err(error))=>{
                        use tungstenite::Error as FrameError;
                        match error.into_inner().downcast_ref::<FrameError>(){
                            Some(FrameError::Utf8(_))=>{let _=socket.send(close(1007,INVALID_UTF8)).await;}
                            Some(FrameError::Capacity(_))=>{let _=socket.send(close(1009,TOO_BIG)).await;}
                            _=>{}
                        }
                        break;
                    }
                };
                match message {
                    Message::Text(text) => {
                        let text = text.as_str();
                        if text.encode_utf16().count()>TEXT_LIMIT {
                            let _=socket.send(close(1009,TOO_BIG)).await;
                            break;
                        }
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
                    Message::Binary(_)=>{
                        let _=socket.send(close(1003,"Binary messages not supported")).await;
                        break;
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
        tracing::warn!("[WebSocket] 消息不是合法的 JSON");
        return;
    };
    let Some(message_type) = frame.r#type.filter(|t| !t.is_empty()) else {
        tracing::warn!("[WebSocket] 消息类型为空");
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
    use axum::extract::{FromRequestParts, Request};

    use super::*;

    /// 逐个补上请求头，每次报 Spring 顺序里的下一项。
    #[tokio::test]
    async fn rejects_handshake_in_spring_order() {
        let mut headers = HeaderMap::new();
        for (name, value, status, body) in [
            (
                header::ACCEPT,
                "*/*",
                400,
                "Can \"Upgrade\" only to \"WebSocket\".",
            ),
            (
                header::UPGRADE,
                "WebSocket",
                400,
                "\"Connection\" must be \"upgrade\".",
            ),
            (header::CONNECTION, "Upgrade", 400, ""),
            (
                header::SEC_WEBSOCKET_KEY,
                "dGhlIHNhbXBsZSBub25jZQ==",
                426,
                "",
            ),
        ] {
            headers.insert(name, value.parse().unwrap());
            let (mut parts, _) = Request::new(()).into_parts();
            parts.headers = headers.clone();
            let error = WebSocketUpgrade::from_request_parts(&mut parts, &())
                .await
                .unwrap_err();
            let response = rejected_handshake(error, &headers);
            assert_eq!(response.status(), status);
            let bytes = axum::body::to_bytes(response.into_body(), 1024)
                .await
                .unwrap();
            assert_eq!(bytes, body);
        }
    }
}
