//! 多实例的推送总线，对应 Java `yudao.websocket.sender-type` 与 `yudao.sse.sender-type` 的 `redis`、
//! `kafka`、`rabbitmq`、`rocketmq` 发送器（`RedisWebSocketMessageSender`、`KafkaWebSocketMessageSender`、
//! `RabbitMQWebSocketMessageSender`、`RocketMQWebSocketMessageSender` 及各自的 `*MessageConsumer`，SSE 的
//! `*SseMessageSender` 相同）。归 WebSocket 所有；SSE 经 `websocket` 模块的 crate 内入口复用同一实现。
//!
//! 本模块不依赖连接表：收到的消息经 [`Deliver`] 回调交给 `websocket`、`sse` 的发送器投递。公开的
//! 类型（[`SenderType`]、[`SenderNames`]、[`SenderBrokers`]、[`SenderError`]）由这两个模块重新导出。
//! 连接、发布与订阅的传输在 `crate::mq`，这里只决定报文（[`wire`]）、类型头与租户头。
//!
//! 发送时只发布到总线，不直接投递；每个实例（含发送方自己）从总线收到后按会话编号、用户、
//! 用户类型与租户投递给本实例的连接，与 Java 各 `*MessageConsumer` 相同。报文与 Java 互通：
//! - Redis：频道 `RedisWebSocketMessage`（字段平铺，附 `headers`）、`RedisSseMessage`
//!   （`{"headers", "message"}`），对应 `RedisMQTemplate#send`。
//! - Kafka、RabbitMQ、RocketMQ：消息体是 `KafkaWebSocketMessage` 等平铺 JSON；Kafka 与 RabbitMQ
//!   带 Spring 的 `__TypeId__` 类型头。
//!
//! 各发送器分别由 cargo 特性 `ws-redis`、`mq-kafka`、`mq-rabbitmq`、`mq-rocketmq` 编入
//! （`yudao-server` 用同名特性转发），默认构建只有进程内的 `local`。选择未编入的发送器时启动失败，
//! 错误里列出已编入的发送器。

// 没有编入任何总线发送器时，发布与订阅只有类型、没有调用方
#![cfg_attr(
    not(any(
        feature = "ws-redis",
        feature = "mq-kafka",
        feature = "mq-rabbitmq",
        feature = "mq-rocketmq"
    )),
    allow(dead_code)
)]

use std::sync::{Arc, OnceLock};

use crate::Error;

#[cfg(all(
    test,
    any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq")
))]
mod cluster_tests;
mod wire;

pub(crate) use wire::{BusMessage, Kind};
use wire::{Envelope, decode};

/// 日志 target 沿用移动前的模块路径，已有的按模块过滤（如 `RUST_LOG`）不受目录调整影响。
const LOG_TARGET: &str = "yudao_framework::message_bus";

/// 收到总线消息后投递给本实例连接的回调，返回投递数。
pub(crate) type Deliver = Arc<dyn Fn(&BusMessage) -> usize + Send + Sync>;

/// 发送器类型。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum SenderType {
    /// 只投递本实例的连接（单实例）。
    #[default]
    Local,
    Redis,
    RocketMq,
    Kafka,
    RabbitMq,
}

impl SenderType {
    /// 大小写不敏感，对应 Java 校验 `(?i)local|redis|rocketmq|kafka|rabbitmq`。
    pub fn parse(value: &str) -> Option<Self> {
        match value.to_ascii_lowercase().as_str() {
            "local" => Some(Self::Local),
            "redis" => Some(Self::Redis),
            "rocketmq" => Some(Self::RocketMq),
            "kafka" => Some(Self::Kafka),
            "rabbitmq" => Some(Self::RabbitMq),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Local => "local",
            Self::Redis => "redis",
            Self::RocketMq => "rocketmq",
            Self::Kafka => "kafka",
            Self::RabbitMq => "rabbitmq",
        }
    }

    /// 启用该发送器的 cargo 特性；`local` 总是编入。
    pub fn feature(self) -> Option<&'static str> {
        match self {
            Self::Local => None,
            Self::Redis => Some("ws-redis"),
            Self::RocketMq => Some("mq-rocketmq"),
            Self::Kafka => Some("mq-kafka"),
            Self::RabbitMq => Some("mq-rabbitmq"),
        }
    }

    /// 本次构建编入的发送器。
    pub fn compiled() -> Vec<Self> {
        let mut senders = vec![Self::Local];
        if cfg!(feature = "ws-redis") {
            senders.push(Self::Redis);
        }
        if cfg!(feature = "mq-rocketmq") {
            senders.push(Self::RocketMq);
        }
        if cfg!(feature = "mq-kafka") {
            senders.push(Self::Kafka);
        }
        if cfg!(feature = "mq-rabbitmq") {
            senders.push(Self::RabbitMq);
        }
        senders
    }

    // 四种总线发送器都编入时没有调用方
    #[cfg_attr(
        all(
            feature = "ws-redis",
            feature = "mq-kafka",
            feature = "mq-rabbitmq",
            feature = "mq-rocketmq"
        ),
        allow(dead_code)
    )]
    fn not_compiled(self) -> SenderError {
        SenderError::NotCompiled {
            sender: self.as_str(),
            feature: self.feature().unwrap_or_default(),
            available: Self::compiled()
                .iter()
                .map(|sender| sender.as_str())
                .collect::<Vec<_>>()
                .join("、"),
        }
    }
}

/// MQ 的主题、消费组、交换机与队列名，对应 Java `sender-rocketmq`、`sender-kafka`、
/// `sender-rabbitmq`。默认值取 Java `application.yaml`（`spring.application.name` 为 `yudao-server`）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SenderNames {
    /// Kafka 与 RocketMQ 的主题。
    pub topic: String,
    /// Kafka 与 RocketMQ 的消费组。Kafka 与 Java 一样追加随机后缀，每个实例各成一组。
    pub consumer_group: String,
    /// RabbitMQ 的 Topic 交换机。
    pub exchange: String,
    /// RabbitMQ 队列名前缀，每个实例追加随机后缀并在断开后自动删除。
    pub queue: String,
}

impl SenderNames {
    pub(crate) fn with_prefix(prefix: &str) -> Self {
        Self {
            topic: prefix.to_owned(),
            consumer_group: format!("{prefix}-consumer"),
            exchange: format!("{prefix}-exchange"),
            queue: format!("{prefix}-queue"),
        }
    }

    pub fn websocket_default() -> Self {
        Self::with_prefix("yudao-server-websocket")
    }

    pub fn sse_default() -> Self {
        Self::with_prefix("yudao-server-sse")
    }
}

/// 消息服务地址。可能含密码，不派生 `Debug`。为空时取 Spring 的默认地址。
#[derive(Clone, Default)]
pub struct SenderBrokers {
    /// Redis 连接串，Java 复用 `spring.data.redis`。
    pub redis_url: Option<String>,
    /// 对应 `spring.kafka.bootstrap-servers`，逗号分隔，默认 `localhost:9092`。
    pub kafka_bootstrap_servers: Option<String>,
    /// AMQP 连接串，对应 `spring.rabbitmq.*`，默认 `amqp://guest:guest@localhost:5672/%2f`。
    pub rabbitmq_url: Option<String>,
    /// 对应 `rocketmq.name-server`，默认 `127.0.0.1:9876`。
    pub rocketmq_name_server: Option<String>,
}

/// 启动发送器失败。不带连接串，避免把密码写进日志。
#[derive(Debug, thiserror::Error)]
pub enum SenderError {
    #[error("推送发送器 {sender} 未编入（需要 cargo 特性 {feature}），可用：{available}")]
    NotCompiled {
        sender: &'static str,
        feature: &'static str,
        available: String,
    },
    #[error("推送发送器 {sender} 的配置 {setting} 不合法")]
    InvalidSetting {
        sender: &'static str,
        setting: &'static str,
    },
    #[error("推送发送器 {sender} 连接失败：{reason}")]
    Connect {
        sender: &'static str,
        reason: String,
    },
    #[error("推送发送器已启动")]
    AlreadyStarted,
}

#[cfg(any(
    feature = "ws-redis",
    feature = "mq-kafka",
    feature = "mq-rabbitmq",
    feature = "mq-rocketmq"
))]
impl From<crate::mq::MqError> for SenderError {
    fn from(error: crate::mq::MqError) -> Self {
        match error {
            crate::mq::MqError::InvalidSetting { broker, setting } => Self::InvalidSetting {
                sender: broker,
                setting,
            },
            crate::mq::MqError::Connect { broker, reason } => Self::Connect {
                sender: broker,
                reason,
            },
        }
    }
}

/// 收到一条总线报文：解码后投递本实例的连接。报文不合法时只记日志（不记内容）。
fn receive(
    deliver: &Deliver,
    kind: Kind,
    envelope: Envelope,
    sender: &'static str,
    payload: &[u8],
    header_tenant: Option<&str>,
) {
    match decode(kind, envelope, payload, header_tenant) {
        Ok(message) => {
            let delivered = (**deliver)(&message);
            tracing::debug!(
                target: LOG_TARGET,
                kind = kind.label(),
                sender,
                delivered,
                event_id = message.event_id.as_deref().unwrap_or_default(),
                "[message_bus] 收到总线消息"
            );
        }
        Err(reason) => tracing::warn!(
            target: LOG_TARGET,
            kind = kind.label(),
            sender,
            bytes = payload.len(),
            reason,
            "[message_bus] 总线消息不合法，已忽略"
        ),
    }
}

/// 把订阅到的报文交给 [`receive`] 的传输回调。
#[cfg(any(
    feature = "ws-redis",
    feature = "mq-kafka",
    feature = "mq-rabbitmq",
    feature = "mq-rocketmq"
))]
fn on_receive(
    deliver: Deliver,
    kind: Kind,
    envelope: Envelope,
    sender: SenderType,
) -> crate::mq::Receive {
    Arc::new(move |payload, header_tenant| {
        receive(
            &deliver,
            kind,
            envelope,
            sender.as_str(),
            payload,
            header_tenant,
        );
    })
}

/// Kafka、RabbitMQ、RocketMQ 的一条报文：平铺 JSON，类型头取 `type_id`，带租户时加租户头。
#[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
fn plain(kind: Kind, type_id: &'static str, message: &BusMessage) -> crate::mq::Outgoing {
    crate::mq::Outgoing {
        payload: wire::encode(kind, Envelope::Plain, message),
        type_id,
        tenant_id: message.tenant_id,
        event_id: message.event_id.clone(),
    }
}

/// 一种长连接的发布端。
pub(crate) enum Publisher {
    #[cfg(feature = "ws-redis")]
    Redis(crate::mq::redis::RedisPublisher),
    #[cfg(feature = "mq-kafka")]
    Kafka(Box<crate::mq::kafka::KafkaPublisher>),
    #[cfg(feature = "mq-rabbitmq")]
    RabbitMq(Box<crate::mq::rabbitmq::RabbitMqPublisher>),
    #[cfg(feature = "mq-rocketmq")]
    RocketMq(Box<dyn crate::mq::rocketmq::Publish>),
}

impl Publisher {
    pub(crate) async fn publish(&self, kind: Kind, message: &BusMessage) -> crate::Result<()> {
        #[cfg(not(any(
            feature = "ws-redis",
            feature = "mq-kafka",
            feature = "mq-rabbitmq",
            feature = "mq-rocketmq"
        )))]
        let _ = (kind, message);
        match *self {
            #[cfg(feature = "ws-redis")]
            Self::Redis(ref publisher) => {
                publisher
                    .publish(wire::encode(kind, Envelope::Redis, message))
                    .await
            }
            #[cfg(feature = "mq-kafka")]
            Self::Kafka(ref publisher) => {
                publisher
                    .publish(&plain(kind, kind.kafka_type_id(), message))
                    .await
            }
            #[cfg(feature = "mq-rabbitmq")]
            Self::RabbitMq(ref publisher) => {
                publisher
                    .publish(&plain(kind, kind.rabbitmq_type_id(), message))
                    .await
            }
            #[cfg(feature = "mq-rocketmq")]
            Self::RocketMq(ref publisher) => publisher.publish(&plain(kind, "", message)).await,
        }
    }
}

/// 一种长连接的发送出口：本地发送器直接投递，总线发送器只发布到总线。
/// `WebSocketMessageSender`、`SseMessageSender` 各持有一个。
#[derive(Default)]
pub(crate) struct Outbound {
    /// `start` 之后固定；本地发送器或未开启时里面是 `None`。
    publisher: OnceLock<Option<Publisher>>,
}

impl Outbound {
    /// 按配置连接总线发送器并订阅，本地发送器与未开启时不需要连接。只能调用一次。
    pub(crate) async fn start(
        &self,
        kind: Kind,
        enabled: bool,
        sender: SenderType,
        names: &SenderNames,
        brokers: &SenderBrokers,
        deliver: Deliver,
    ) -> std::result::Result<(), SenderError> {
        if self.publisher.get().is_some() {
            return Err(SenderError::AlreadyStarted);
        }
        let publisher = if enabled && sender != SenderType::Local {
            Some(start(kind, sender, names, brokers, deliver).await?)
        } else {
            None
        };
        self.publisher
            .set(publisher)
            .map_err(|_| SenderError::AlreadyStarted)
    }

    /// 本地发送器直接 `deliver`；总线发送器只发布，由订阅（含本实例）投递。
    pub(crate) async fn send(
        &self,
        kind: Kind,
        sender: SenderType,
        message: &BusMessage,
        deliver: impl FnOnce(&BusMessage) -> usize,
    ) -> crate::Result<()> {
        if sender == SenderType::Local {
            deliver(message);
            return Ok(());
        }
        let Some(Some(publisher)) = self.publisher.get() else {
            return Err(Error::internal(format!(
                "推送发送器 {} 未启动",
                sender.as_str()
            )));
        };
        publisher.publish(kind, message).await
    }
}

/// 连接一种发送器：建立发布端，订阅总线并在后台投递。订阅在返回前已生效。
async fn start(
    kind: Kind,
    sender: SenderType,
    names: &SenderNames,
    brokers: &SenderBrokers,
    deliver: Deliver,
) -> std::result::Result<Publisher, SenderError> {
    #[cfg(not(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq")))]
    let _ = names;
    #[cfg(not(any(
        feature = "ws-redis",
        feature = "mq-kafka",
        feature = "mq-rabbitmq",
        feature = "mq-rocketmq"
    )))]
    let _ = (kind, brokers, &deliver);
    match sender {
        SenderType::Local => unreachable!("本地发送器不经过总线"),
        SenderType::Redis => {
            #[cfg(feature = "ws-redis")]
            return Ok(Publisher::Redis(
                crate::mq::redis::connect(
                    brokers.redis_url.as_deref(),
                    kind.redis_channel(),
                    kind.label(),
                    on_receive(deliver, kind, Envelope::Redis, sender),
                )
                .await?,
            ));
            #[cfg(not(feature = "ws-redis"))]
            Err(sender.not_compiled())
        }
        SenderType::Kafka => {
            #[cfg(feature = "mq-kafka")]
            return Ok(Publisher::Kafka(Box::new(
                crate::mq::kafka::connect(
                    brokers.kafka_bootstrap_servers.as_deref(),
                    &names.topic,
                    &names.consumer_group,
                    kind.label(),
                    on_receive(deliver, kind, Envelope::Plain, sender),
                )
                .await?,
            )));
            #[cfg(not(feature = "mq-kafka"))]
            Err(sender.not_compiled())
        }
        SenderType::RabbitMq => {
            #[cfg(feature = "mq-rabbitmq")]
            return Ok(Publisher::RabbitMq(Box::new(
                crate::mq::rabbitmq::connect(
                    brokers.rabbitmq_url.as_deref(),
                    &names.exchange,
                    &names.queue,
                    kind.label(),
                    on_receive(deliver, kind, Envelope::Plain, sender),
                )
                .await?,
            )));
            #[cfg(not(feature = "mq-rabbitmq"))]
            Err(sender.not_compiled())
        }
        SenderType::RocketMq => {
            #[cfg(feature = "mq-rocketmq")]
            return Ok(Publisher::RocketMq(
                crate::mq::rocketmq::connect(
                    brokers.rocketmq_name_server.as_deref(),
                    &names.topic,
                    &names.consumer_group,
                    kind.label(),
                    on_receive(deliver, kind, Envelope::Plain, sender),
                )
                .await?,
            ));
            #[cfg(not(feature = "mq-rocketmq"))]
            Err(sender.not_compiled())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sender_type_is_case_insensitive() {
        assert_eq!(SenderType::parse("Redis"), Some(SenderType::Redis));
        assert_eq!(SenderType::parse("ROCKETMQ"), Some(SenderType::RocketMq));
        assert_eq!(SenderType::parse("mqtt"), None);
    }
}
