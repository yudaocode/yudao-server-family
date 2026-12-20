//! SSE 在线推送（`/infra/sse`），对应 Java `yudao-spring-boot-starter-websocket` 的 `sse` 部分：
//! [`SseMessageSender`] 同时承担 `SseEmitterSessionManager`（本实例的连接表）与
//! `SseMessageSender`（发送入口）。
//!
//! - 默认关闭（`yudao.sse.enable=false`）。首帧 `connected`，业务帧 `id`/`event`/`data`，
//!   按心跳间隔发注释帧 `: ping <毫秒>`，令牌过期时以 `TOKEN_INVALID` 关闭。
//! - 同一用户同一 `clientId` 重复连接时，旧连接以 `REPLACED` 关闭；`clientId` 为空串按未传，
//!   非空且不合法时 400（Java `SseController#connect`）；不带 `clientId` 的连接可以有多条。
//! - 推送必须指定租户，只发给该租户内按用户类型（可选用户编号）匹配的连接；规则见 `websocket`
//!   模块的说明。
//! - 发送器（[`SenderType`]）：`local` 直接投递本实例；`redis`、`kafka`、`rabbitmq`、`rocketmq`
//!   只发布到总线，各实例订阅后投递，报文与 Java 互通（分别由 cargo 特性 `ws-redis`、
//!   `mq-kafka`、`mq-rabbitmq`、`mq-rocketmq` 编入）。
//!
//! 连接生命周期（Rust 的有界策略，Java 只在心跳检查过期）：
//! - 每个连接的发送队列最多 256 条，积压满时断开该连接；断开时从连接表移除。
//! - 每隔 [`SseConfig::credential_check_interval`] 用建立连接时的令牌重新校验：令牌过期、被删除
//!   或不再属于同一用户时发送 `close: TOKEN_INVALID`。数据库暂时不可用时保留连接、记警告。
//! - 连接满 [`SseConfig::emitter_timeout`]（Java `emitter-timeout` 默认 30 分钟）后结束，
//!   由浏览器按 `retry` 重连并重新认证。
//! - 停机（[`SseMessageSender::shutdown`]，server 收到停机信号时调用）：置位停机信号，之后的新连接
//!   返回 503。每条连接的流优先选中这个信号（不经发送队列），下一次被轮询时发出 `close: SHUTDOWN`
//!   （`reconnect=true`）后结束：队列里尚未发出的消息不再发送，正在等待的凭据复核直接放弃。
//!   停机先发布信号、再丢弃各连接的发送端，流若在同一轮轮询里先读到信号未置位、随后才见到队列关闭，
//!   按已发布的信号同样发出一次 `SHUTDOWN`；信号未置位时队列关闭（连接被移出连接表，如发送队列已满）
//!   直接结束，不发关闭帧。流只在 HTTP 层能继续写出时被轮询，客户端不读、写出受阻的连接只能尽力送达；进程的停机上限
//!   由 server 兜底。
//!
//! 文件：`sender`（连接表、发送入口与停机）、`handler`（连接与关闭端点、每条连接的事件流）、
//! `codec`（帧编码）、`close_reason`（关闭原因）。总线复用 `websocket` 的实现。

use std::time::Duration;

use crate::Error;

mod close_reason;
mod codec;
mod handler;
mod sender;

pub use crate::websocket::{SenderBrokers, SenderError, SenderNames, SenderType};
pub use sender::SseMessageSender;

/// 总线集群测试在 `websocket::message_bus` 里读取 SSE 连接的出站消息。
#[cfg(all(
    test,
    any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq")
))]
pub(crate) use sender::SseOut;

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
