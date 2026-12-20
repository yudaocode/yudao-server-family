//! WebSocket 配置，对应 Java `yudao.websocket.*`。

use std::time::Duration;

use super::{SenderNames, SenderType};

/// WebSocket 配置，对应 Java `yudao.websocket.*`。
#[derive(Debug, Clone)]
pub struct WebSocketConfig {
    pub enable: bool,
    pub path: String,
    /// 对应 `yudao.websocket.sender-type`，默认 `local`。
    pub sender: SenderType,
    /// 对应 `yudao.websocket.sender-kafka` 等的主题、交换机名。
    pub names: SenderNames,
    /// 长连接重新校验令牌的间隔（Rust 新增，默认 25 秒）。
    pub credential_check_interval: Duration,
}

impl Default for WebSocketConfig {
    fn default() -> Self {
        Self {
            enable: true,
            path: "/infra/ws".into(),
            sender: SenderType::Local,
            names: SenderNames::websocket_default(),
            credential_check_interval: Duration::from_secs(25),
        }
    }
}
