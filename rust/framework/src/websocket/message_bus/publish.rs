//! 发布端与发送出口，以及收到总线报文后的解码与投递。

use std::sync::{Arc, OnceLock};

use super::config::{SenderBrokers, SenderError, SenderNames, SenderType};
use super::start::start;
use super::wire::{BusMessage, Envelope, Kind, decode};
use crate::Error;

/// 日志 target 沿用移动前的模块路径，已有的按模块过滤（如 `RUST_LOG`）不受目录调整影响。
const LOG_TARGET: &str = "yudao_framework::message_bus";

/// 收到总线消息后投递给本实例连接的回调，返回投递数。
pub(crate) type Deliver = Arc<dyn Fn(&BusMessage) -> usize + Send + Sync>;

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
pub(super) fn on_receive(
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
        payload: super::wire::encode(kind, Envelope::Plain, message),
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
                    .publish(super::wire::encode(kind, Envelope::Redis, message))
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
