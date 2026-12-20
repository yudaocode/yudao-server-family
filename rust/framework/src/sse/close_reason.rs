//! SSE 连接的关闭原因，对应 Java `SseCloseReasonEnum`：四个值的名称、`reconnect` 与描述逐一对齐 Java。

/// 关闭原因，写入 `close` 事件的 `reason`、`reconnect`、`message`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum SseCloseReason {
    /// 同一客户端重新连接，旧连接被替换。
    Replaced,
    /// 客户端主动关闭。
    ClientClose,
    /// 服务端停机，前端应重连其它节点。
    Shutdown,
    /// 访问令牌已失效。
    TokenInvalid,
}

impl SseCloseReason {
    /// Java 枚举名，即 `close` 事件的 `reason`。
    pub(crate) fn name(self) -> &'static str {
        match self {
            Self::Replaced => "REPLACED",
            Self::ClientClose => "CLIENT_CLOSE",
            Self::Shutdown => "SHUTDOWN",
            Self::TokenInvalid => "TOKEN_INVALID",
        }
    }

    /// 前端是否应重连，对应 Java `reconnect`。
    pub(crate) fn reconnect(self) -> bool {
        matches!(self, Self::Shutdown)
    }

    /// 对应 Java `description`。
    pub(crate) fn description(self) -> &'static str {
        match self {
            Self::Replaced => "同一客户端重新连接，旧连接被替换",
            Self::ClientClose => "客户端主动关闭",
            Self::Shutdown => "服务端停机，请重连其它节点",
            Self::TokenInvalid => "访问令牌已失效，请重新登录",
        }
    }
}
