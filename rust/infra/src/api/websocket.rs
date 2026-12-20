//! Java `WebSocketSenderApi`。

use yudao_framework::Result;
use yudao_framework::websocket::WebSocketMessageSender;

/// Java `WebSocketSenderApi`：其它模块经这里发送 WebSocket 消息，包装 server 创建的发送器。
#[derive(Clone)]
pub struct WebSocketSenderApi(WebSocketMessageSender);

impl WebSocketSenderApi {
    pub fn new(sender: WebSocketMessageSender) -> Self {
        Self(sender)
    }

    /// Java `send(userType, userId, messageType, messageContent)`：`user_id` 为空时发给该用户类型的全部
    /// 连接。只发给 `tenant_id` 租户；WebSocket 关闭时不发送。
    pub async fn send(
        &self,
        user_type: i16,
        user_id: Option<i64>,
        tenant_id: i64,
        message_type: &str,
        message_content: String,
    ) -> Result<()> {
        self.0
            .send(user_type, user_id, tenant_id, message_type, message_content)
            .await
    }
}
