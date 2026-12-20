//! WebSocket 在线推送（`/infra/ws`），对应 Java `yudao-spring-boot-starter-websocket`：
//! [`WebSocketMessageSender`] 同时承担 `WebSocketSessionManager`（本实例的连接表）与
//! `WebSocketMessageSender`（发送入口），客户端帧由 [`WebSocketMessageListener`] 处理。
//!
//! - 默认开启。令牌取请求头 `Authorization` 或参数 `token`（访问令牌或刷新令牌），由全局认证层
//!   解析；文本 `ping` 回 `pong`；业务帧是 `{"type", "content"}`，`content` 为 JSON 字符串。
//! - 同一用户同一 `clientId` 重复连接时，旧连接以 4001 `REPLACED` 关闭；`clientId` 不合法时忽略
//!   （Java `LoginUserHandshakeInterceptor`）；不带 `clientId` 的连接可以有多条。
//! - 推送必须指定租户，只发给该租户内按用户类型（可选用户编号）匹配的连接。Java 取
//!   `TenantContextHolder`，忽略租户时为 null 会发给全部租户；Rust 不发起不带租户的广播，
//!   但从总线收到其它实例（如 Java）的空租户消息时与 Java 一样不过滤租户。
//! - 发送器（[`SenderType`]）：`local` 直接投递本实例；`redis`、`kafka`、`rabbitmq`、`rocketmq`
//!   只发布到总线，各实例订阅后投递，报文与 Java 互通（分别由 cargo 特性 `ws-redis`、
//!   `mq-kafka`、`mq-rabbitmq`、`mq-rocketmq` 编入）。总线（`message_bus`）归本模块，SSE 经下面的
//!   crate 内入口复用。
//!
//! 连接生命周期（Rust 的有界策略）：
//! - 每个连接的发送队列最多 256 条，积压满时断开该连接（Java 用 `ConcurrentWebSocketSessionDecorator`
//!   的 5 秒、100 KB 上限断开慢连接）；断开时从连接表移除。
//! - 每隔 [`WebSocketConfig::credential_check_interval`] 用建立连接时的令牌重新校验：令牌过期、
//!   被删除（登出、账号禁用或删除）或不再属于同一用户时，以关闭码 4401 `TOKEN_INVALID` 关闭。
//!   数据库暂时不可用时保留连接、记警告。
//!
//! 文件：`sender`（连接表与发送入口）、`handler`（握手、连接循环与客户端帧分发）、`message_bus`
//! （多实例总线）、`connection`（与 SSE 共用的连接身份、会话表、投递规则与凭据复核，crate 内复用）。

use std::time::Duration;

pub(crate) mod connection;
mod handler;
mod message_bus;
mod sender;

pub use connection::Connection;
pub use handler::WebSocketMessageListener;
pub use message_bus::{SenderBrokers, SenderError, SenderNames, SenderType};
pub use sender::WebSocketMessageSender;

/// 推送总线的 crate 内入口：`sse` 与 `connection` 经这里复用同一实现。
pub(crate) use message_bus::{BusMessage, Deliver, Kind, Outbound};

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
