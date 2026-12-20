//! Java `SseSenderApi`。

use yudao_framework::Result;
use yudao_framework::sse::SseMessageSender;

/// Java `SseSenderApi`：其它模块经这里发送 SSE 消息，包装 server 创建的发送器。
#[derive(Clone)]
pub struct SseSenderApi(SseMessageSender);

impl SseSenderApi {
    pub fn new(sender: SseMessageSender) -> Self {
        Self(sender)
    }

    /// Java `send(userType, userId, messageType, messageContent)`。SSE 未开启时不发送、返回 `None`
    /// （Java `SseSenderApiImpl` 发送器未注入时直接返回）；否则返回事件编号。
    pub async fn send(
        &self,
        user_type: i16,
        user_id: Option<i64>,
        tenant_id: i64,
        message_type: &str,
        message_content: String,
    ) -> Result<Option<String>> {
        self.0
            .send(user_type, user_id, tenant_id, message_type, message_content)
            .await
    }
}
