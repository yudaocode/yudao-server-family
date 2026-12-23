//! RabbitMQ（特性 `mq-rabbitmq`），对应 Java `RabbitMQWebSocketMessageSender`/`RabbitMQSseMessageSender`
//! 使用的 `RabbitTemplate` 与 `@RabbitListener`：
//! - 发布到持久化的 Topic 交换机（Java `new TopicExchange(exchange, true, false)`），路由键为空；
//!   消息体为调用方给的报文，属性 `content_type=application/json`、`content_encoding=UTF-8`，头
//!   `__TypeId__` 为 Java 消息类（Spring `Jackson2JsonMessageConverter`），带租户时加 `tenant-id`。
//! - 每个实例声明 `{queue}-{UUID}` 队列（持久、断开后自动删除）并以空路由键绑定，与 Java
//!   `@QueueBinding` 相同，从而每个实例都收到全部消息；处理后确认。
//! - 发布等 Broker 确认，最长 5 秒，流控期间直接返回错误。
//! - 连接断开时：发布端在下次发送时重连；订阅端每隔一秒重建连接与队列（断开期间的消息丢失）。

use std::time::Duration;

use futures_util::StreamExt;
use lapin::options::{
    BasicAckOptions, BasicConsumeOptions, BasicPublishOptions, ConfirmSelectOptions,
    ExchangeDeclareOptions, QueueBindOptions, QueueDeclareOptions,
};
use lapin::types::{AMQPValue, FieldTable, LongString, ShortString};
use lapin::{
    BasicProperties, Channel, Confirmation, Connection, ConnectionProperties, ExchangeKind,
};
use tokio::sync::Mutex;
use tokio::time::{Instant, timeout, timeout_at};

use super::{HEADER_TENANT_ID, MqError, Outgoing, RECONNECT_DELAY, Receive};

/// 日志 target 沿用移动前的模块路径，已有的按模块过滤（如 `RUST_LOG`）不受目录调整影响。
const LOG_TARGET: &str = "yudao_framework::message_bus::rabbitmq";

const RABBITMQ: &str = "rabbitmq";
/// Spring Boot `spring.rabbitmq.*` 的默认值。
const DEFAULT_URL: &str = "amqp://guest:guest@localhost:5672/%2f";
/// 单条消息从等锁到收到确认的最长时间。
const PUBLISH_TIMEOUT: Duration = Duration::from_secs(5);
/// 单次建立连接、声明与订阅的最长时间。
const CONNECT_TIMEOUT: Duration = Duration::from_secs(10);

pub(crate) struct RabbitMqPublisher {
    url: String,
    exchange: String,
    channel: Mutex<Option<(Connection, Channel)>>,
}

impl RabbitMqPublisher {
    /// 发布并等待 Broker 确认，连同等锁、重连总共不超过 [`PUBLISH_TIMEOUT`]：Broker 流控或网络中断时
    /// 返回错误，不让调用方一直等待。
    pub(crate) async fn publish(&self, message: &Outgoing) -> crate::Result<()> {
        let deadline = Instant::now() + PUBLISH_TIMEOUT;
        let expired = |_| crate::Error::internal("RabbitMQ 发布超时");
        let mut guard = timeout_at(deadline, self.channel.lock())
            .await
            .map_err(expired)?;
        let reusable = guard.as_ref().is_some_and(|(connection, channel)| {
            connection.status().connected() && channel.status().connected()
        });
        if !reusable {
            *guard = None;
            *guard = Some(
                timeout_at(deadline, open_publisher(&self.url, &self.exchange))
                    .await
                    .map_err(expired)?
                    .map_err(crate::Error::internal)?,
            );
        }
        let Some((connection, channel)) = guard.as_ref() else {
            return Err(crate::Error::internal("RabbitMQ 通道不可用"));
        };
        if connection.status().blocked() {
            return Err(crate::Error::internal("RabbitMQ 流控中，暂不能发布"));
        }
        let mut headers = FieldTable::default();
        headers.insert(
            ShortString::from("__TypeId__"),
            AMQPValue::LongString(LongString::from(message.type_id)),
        );
        if let Some(tenant) = message.tenant_id {
            headers.insert(
                ShortString::from(HEADER_TENANT_ID),
                AMQPValue::LongString(LongString::from(tenant.to_string())),
            );
        }
        let properties = BasicProperties::default()
            .with_content_type(ShortString::from("application/json"))
            .with_content_encoding(ShortString::from("UTF-8"))
            .with_headers(headers);
        let result = timeout_at(deadline, async {
            channel
                .basic_publish(
                    ShortString::from(self.exchange.as_str()),
                    ShortString::from(""),
                    BasicPublishOptions::default(),
                    message.payload.as_bytes(),
                    properties,
                )
                .await?
                .await
        })
        .await;
        match result {
            Ok(Ok(Confirmation::Ack(_))) => Ok(()),
            Ok(Ok(_)) => Err(crate::Error::internal("RabbitMQ 未确认消息")),
            Ok(Err(error)) => {
                // 下次发送重建连接
                *guard = None;
                Err(crate::Error::internal(error))
            }
            Err(elapsed) => {
                // 流控时保留连接等解除，避免每次发送都新开连接；其它情况按连接失效处理
                if !connection.status().blocked() {
                    *guard = None;
                }
                Err(expired(elapsed))
            }
        }
    }
}

/// 建立连接与通道，声明交换机。
async fn open(url: &str, exchange: &str) -> lapin::Result<(Connection, Channel)> {
    let connection = Connection::connect(url, ConnectionProperties::default()).await?;
    let channel = connection.create_channel().await?;
    channel
        .exchange_declare(
            ShortString::from(exchange),
            ExchangeKind::Topic,
            ExchangeDeclareOptions {
                durable: true,
                ..ExchangeDeclareOptions::default()
            },
            FieldTable::default(),
        )
        .await?;
    Ok((connection, channel))
}

/// 发布用的连接与通道，开启发布确认：未开启时 Broker 不确认，丢失的消息也会当作成功。
async fn open_publisher(url: &str, exchange: &str) -> lapin::Result<(Connection, Channel)> {
    let (connection, channel) = open(url, exchange).await?;
    channel
        .confirm_select(ConfirmSelectOptions::default())
        .await?;
    Ok((connection, channel))
}

/// 交换机与本实例队列名前缀。
#[derive(Clone)]
struct Names {
    exchange: String,
    queue: String,
}

/// 在 [`CONNECT_TIMEOUT`] 内完成连接操作。
async fn within<T>(work: impl Future<Output = lapin::Result<T>>) -> Result<T, MqError> {
    match timeout(CONNECT_TIMEOUT, work).await {
        Ok(result) => result.map_err(|error| MqError::connect(RABBITMQ, error)),
        Err(elapsed) => Err(MqError::connect(RABBITMQ, elapsed)),
    }
}

/// 声明本实例的队列并开始消费。
async fn subscribe(
    url: &str,
    names: &Names,
) -> lapin::Result<(Connection, lapin::Consumer, String)> {
    let (connection, channel) = open(url, &names.exchange).await?;
    let queue = format!("{}-{}", names.queue, uuid::Uuid::new_v4());
    channel
        .queue_declare(
            ShortString::from(queue.as_str()),
            QueueDeclareOptions {
                durable: true,
                auto_delete: true,
                ..QueueDeclareOptions::default()
            },
            FieldTable::default(),
        )
        .await?;
    channel
        .queue_bind(
            ShortString::from(queue.as_str()),
            ShortString::from(names.exchange.as_str()),
            ShortString::from(""),
            QueueBindOptions::default(),
            FieldTable::default(),
        )
        .await?;
    let consumer = channel
        .basic_consume(
            ShortString::from(queue.as_str()),
            ShortString::from(format!("yudao-push-{}", uuid::Uuid::new_v4().simple())),
            BasicConsumeOptions::default(),
            FieldTable::default(),
        )
        .await?;
    Ok((connection, consumer, queue))
}

/// 头里的 `tenant-id`（Java 拦截器写入的字符串或整数）。
fn header_tenant(properties: &BasicProperties) -> Option<String> {
    let value = properties
        .headers()
        .as_ref()?
        .inner()
        .get(HEADER_TENANT_ID)?;
    match value {
        AMQPValue::LongString(text) => Some(String::from_utf8_lossy(text.as_bytes()).into_owned()),
        AMQPValue::ShortString(text) => Some(text.as_str().to_owned()),
        AMQPValue::LongLongInt(number) => Some(number.to_string()),
        AMQPValue::LongInt(number) => Some(number.to_string()),
        _ => None,
    }
}

/// 连接、声明交换机，并以 `{queue}-{UUID}` 队列订阅，收到的报文在后台交给 `receive`。订阅在返回前
/// 已生效。`scope` 只用于日志。
pub(crate) async fn connect(
    url: Option<&str>,
    exchange: &str,
    queue: &str,
    scope: &'static str,
    receive: Receive,
) -> Result<RabbitMqPublisher, MqError> {
    for (setting, value) in [("exchange", exchange), ("queue", queue)] {
        if value.is_empty() {
            return Err(MqError::InvalidSetting {
                broker: RABBITMQ,
                setting,
            });
        }
    }
    let url = url
        .filter(|url| !url.is_empty())
        .unwrap_or(DEFAULT_URL)
        .to_owned();
    let names = Names {
        exchange: exchange.to_owned(),
        queue: queue.to_owned(),
    };
    let (connection, channel) = within(open_publisher(&url, exchange)).await?;
    let first = within(subscribe(&url, &names)).await?;
    tracing::info!(
        target: LOG_TARGET,
        kind = scope,
        exchange,
        queue = first.2,
        "[message_bus] RabbitMQ 发送器已订阅"
    );
    tokio::spawn(run_subscriber(receive, scope, url.clone(), names, first));
    Ok(RabbitMqPublisher {
        url,
        exchange: exchange.to_owned(),
        channel: Mutex::new(Some((connection, channel))),
    })
}

async fn run_subscriber(
    receive: Receive,
    scope: &'static str,
    url: String,
    names: Names,
    first: (Connection, lapin::Consumer, String),
) {
    let mut next = Some(first);
    loop {
        let (_connection, mut consumer, _queue) = match next.take() {
            Some(subscription) => subscription,
            None => match within(subscribe(&url, &names)).await {
                Ok(subscription) => {
                    tracing::info!(
                        target: LOG_TARGET,
                        kind = scope,
                        queue = subscription.2,
                        "[message_bus] RabbitMQ 订阅已恢复"
                    );
                    subscription
                }
                Err(error) => {
                    tracing::warn!(
                        target: LOG_TARGET,
                        kind = scope,
                        ?error,
                        "[message_bus] RabbitMQ 重新订阅失败"
                    );
                    tokio::time::sleep(RECONNECT_DELAY).await;
                    continue;
                }
            },
        };
        while let Some(delivery) = consumer.next().await {
            let delivery = match delivery {
                Ok(delivery) => delivery,
                Err(error) => {
                    tracing::warn!(
                        target: LOG_TARGET,
                        kind = scope,
                        %error,
                        "[message_bus] RabbitMQ 消费出错"
                    );
                    break;
                }
            };
            let tenant = header_tenant(&delivery.properties);
            (*receive)(&delivery.data, tenant.as_deref());
            if let Err(error) = delivery.ack(BasicAckOptions::default()).await {
                tracing::warn!(
                    target: LOG_TARGET,
                    kind = scope,
                    %error,
                    "[message_bus] RabbitMQ 确认失败"
                );
                break;
            }
        }
        tracing::warn!(
            target: LOG_TARGET,
            kind = scope,
            "[message_bus] RabbitMQ 订阅断开，准备重连"
        );
        tokio::time::sleep(RECONNECT_DELAY).await;
    }
}
