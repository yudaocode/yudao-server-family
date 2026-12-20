//! 按发送器类型连接总线：建立发布端并订阅。

use super::config::{SenderBrokers, SenderError, SenderNames, SenderType};
#[cfg(any(
    feature = "ws-redis",
    feature = "mq-kafka",
    feature = "mq-rabbitmq",
    feature = "mq-rocketmq"
))]
use super::publish::on_receive;
use super::publish::{Deliver, Publisher};
#[cfg(any(
    feature = "ws-redis",
    feature = "mq-kafka",
    feature = "mq-rabbitmq",
    feature = "mq-rocketmq"
))]
use super::wire::Envelope;
use super::wire::Kind;

/// 连接一种发送器：建立发布端，订阅总线并在后台投递。订阅在返回前已生效。
pub(super) async fn start(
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
