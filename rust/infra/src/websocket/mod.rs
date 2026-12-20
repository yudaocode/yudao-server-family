//! WebSocket 演示监听器，对应 Java `module.infra.websocket.DemoWebSocketMessageListener`。
//! 连接管理在 `yudao_framework::websocket`。

use std::sync::Arc;

use serde::{Deserialize, Serialize};
use yudao_framework::common::enums::user_type;
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::web::parse_json_body;
use yudao_framework::websocket::{Connection, WebSocketMessageListener, WebSocketMessageSender};

/// Java `websocket.message.DemoReceiveMessage`，WebSocket 与 SSE 演示共用。
#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct DemoReceiveMessage {
    pub(crate) from_user_id: JsonLong,
    pub(crate) text: Option<String>,
    pub(crate) single: bool,
}

/// Java `DemoSendMessage`。
#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DemoSendMessage {
    to_user_id: Option<i64>,
    text: Option<String>,
}

/// 处理 `demo-message-send`：指定 `toUserId` 时单发，否则发给同租户的全部管理员。
struct DemoWebSocketMessageListener;

impl WebSocketMessageListener for DemoWebSocketMessageListener {
    fn message_type(&self) -> &'static str {
        "demo-message-send"
    }

    fn on_message(&self, sender: &WebSocketMessageSender, from: &Connection, content: &str) {
        // 与 Java Jackson 一样宽松：前端群发时 `toUserId` 传空串，按 null 处理
        let Ok(message) = parse_json_body::<DemoSendMessage>(content.as_bytes()) else {
            tracing::warn!(content, "[onMessage] demo-message-send 内容不是合法的 JSON");
            return;
        };
        let reply = DemoReceiveMessage {
            from_user_id: JsonLong(from.user_id),
            text: message.text,
            single: message.to_user_id.is_some(),
        };
        let Ok(reply) = serde_json::to_string(&reply) else {
            return;
        };
        // 总线发送器需要等待发布结果，不阻塞读取客户端帧；失败只记日志（Java 监听器异常同样只记日志）
        let sender = sender.clone();
        let tenant_id = from.tenant_id;
        tokio::spawn(async move {
            if let Err(error) = sender
                .send(
                    user_type::ADMIN,
                    message.to_user_id,
                    tenant_id,
                    "demo-message-receive",
                    reply,
                )
                .await
            {
                tracing::warn!(%error, "[onMessage] demo-message-receive 发送失败");
            }
        });
    }
}

/// 本模块提供的 WebSocket 监听器，由 server 创建 [`WebSocketMessageSender`] 时传入。
pub fn listeners() -> Vec<Arc<dyn WebSocketMessageListener>> {
    vec![Arc::new(DemoWebSocketMessageListener)]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn demo_message_accepts_empty_to_user_id() {
        let message: DemoSendMessage = parse_json_body(br#"{"text":"hi","toUserId":""}"#).unwrap();
        assert_eq!(message.to_user_id, None);
        let message: DemoSendMessage =
            parse_json_body(br#"{"text":"hi","toUserId":"12"}"#).unwrap();
        assert_eq!(message.to_user_id, Some(12));
    }
}
