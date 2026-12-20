//! SSE 配置，对应 Java `yudao.sse.*`，以及未开启时的错误。

use std::time::Duration;

use super::{SenderNames, SenderType};
use crate::Error;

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

/// SSE 未开启时 `send-demo` 等入口的错误，对应 Java `NOT_IMPLEMENTED`。
pub fn disabled() -> Error {
    Error::of(501, "SSE 未开启，请配置 yudao.sse.enable=true")
}
