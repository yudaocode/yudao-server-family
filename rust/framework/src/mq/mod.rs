//! 默认提供进程内异步事件 [`LocalEvent`]。以下为推送专用的内部传输适配，对应 Java `yudao-spring-boot-starter-mq`（`RedisMQTemplate` 的 Redis
//! Pub/Sub、RabbitMQ 自动配置）以及 `starter-websocket` 各发送器直接使用的 Kafka、RocketMQ 客户端。
//!
//! 只管传输：连接、发布一条字节报文（附 Spring 的 `__TypeId__` 类型头与 `tenant-id` 租户头）、订阅后
//! 把收到的报文与租户头交给 [`Receive`] 回调、断开后重连。不解析报文，也不知道连接表：WebSocket 与 SSE
//! 的报文编解码和投递在 `websocket::message_bus`，它是这里唯一的调用方。
//!
//! 各适配器分别由 cargo 特性 `ws-redis`、`mq-kafka`、`mq-rabbitmq`、`mq-rocketmq` 编入，默认构建的推送仅使用
//! 与传输无关的租户头名称。
//!
//! 文件：`types`（租户头、收到报文的回调、发布的报文、连接错误与重连间隔），以及各适配器。

mod local;
pub use local::LocalEvent;

#[cfg(feature = "mq-kafka")]
pub(crate) mod kafka;
#[cfg(feature = "mq-rabbitmq")]
pub(crate) mod rabbitmq;
#[cfg(feature = "ws-redis")]
pub(crate) mod redis;
#[cfg(feature = "mq-rocketmq")]
pub(crate) mod rocketmq;
mod types;

pub(crate) use types::HEADER_TENANT_ID;
#[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
pub(crate) use types::Outgoing;
#[cfg(any(feature = "ws-redis", feature = "mq-kafka", feature = "mq-rabbitmq"))]
pub(crate) use types::RECONNECT_DELAY;
#[cfg(any(
    feature = "ws-redis",
    feature = "mq-kafka",
    feature = "mq-rabbitmq",
    feature = "mq-rocketmq"
))]
pub(crate) use types::{MqError, Receive};
