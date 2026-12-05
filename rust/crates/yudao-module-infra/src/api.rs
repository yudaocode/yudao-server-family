//! 供 server 与其它模块调用的入口。system 只经这里调用 infra（rust/AGENTS.md 第 2 节）。

use sea_orm::{ConnectionTrait, DatabaseConnection};
use yudao_framework::Result;
use yudao_framework::apilog::{ApiAccessLog, ApiErrorLog, ApiLogWriter};
use yudao_framework::security::BoxFuture;
use yudao_framework::sse::SseMessageSender;
use yudao_framework::websocket::WebSocketMessageSender;

use crate::logger::writer;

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

/// Java `ConfigApi#getConfigValueByKey`：按键读参数配置的值，不校验可见性；不存在为 `None`。
/// `infra_config` 没有租户列。
pub async fn get_config_value_by_key<C: ConnectionTrait>(
    db: &C,
    key: &str,
) -> Result<Option<String>> {
    crate::config::get_config_value_for_api(db, key).await
}

/// API 日志写入，实现 framework 的 [`ApiLogWriter`]，由 server 装到 API 日志中间件。
pub struct DbApiLogWriter(pub DatabaseConnection);

impl ApiLogWriter for DbApiLogWriter {
    fn write_access(&self, log: ApiAccessLog) -> BoxFuture<'_, Result<()>> {
        Box::pin(async move { writer::create_api_access_log(&self.0, log).await })
    }

    fn write_error(&self, log: ApiErrorLog) -> BoxFuture<'_, Result<()>> {
        Box::pin(async move { writer::create_api_error_log(&self.0, log).await })
    }
}
