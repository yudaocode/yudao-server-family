//! RocketMQ 发送器（特性 `mq-rocketmq`），对应 Java `RocketMQWebSocketMessageSender`/`RocketMQSseMessageSender`：
//! - 同步发送到 `topic`（Java `rocketMQTemplate.syncSend`），消息体为平铺 JSON，带租户时加用户属性
//!   `tenant-id`（Java `TenantRocketMQSendMessageHook`）；发送失败返回系统错误（Java 同样抛出）。
//! - 订阅：与 Java `@RocketMQMessageListener(messageModel = BROADCASTING)` 相同，消费组 `consumer_group`、
//!   广播模式，每个实例都收到全部消息；消费位置存在本机（客户端默认 `~/.rocketmq_offsets`，可用环境变量
//!   `rocketmq.client.localOffsetStoreDir` 指定），首次启动从最新位置开始。
//! - 主题需预先创建（或开启 Broker 自动建主题）；消费者只在启动和定时刷新路由时发现主题。
//! - 客户端挂在当前 Tokio 运行时上，不另建线程池，遥测为空实现。

use std::pin::Pin;
use std::sync::Arc;

use rocketmq_client_rust::{
    ClientRuntime, ClientRuntimeConfig, ConsumeConcurrentlyContext, ConsumeConcurrentlyStatus,
    DefaultMQProducer, DefaultMQPushConsumer, MQPushConsumer, MessageListenerConcurrently,
    TelemetryHandle,
};
use rocketmq_model::common::message::message_ext::MessageExt;
use rocketmq_model::common::message::message_single::Message;
use rocketmq_protocol::protocol::heartbeat::message_model::MessageModel;

use super::PushHub;
use super::bus::{
    Envelope, HEADER_TENANT_ID, Kind, Publisher, PushBrokers, PushMessage, PushSenderError,
    SenderNames, encode, receive,
};

const ROCKETMQ: &str = "rocketmq";
/// Java `application-local.yaml` 的 `rocketmq.name-server`。
const DEFAULT_NAME_SERVER: &str = "127.0.0.1:9876";
/// 同步发送的超时（毫秒），与 Java `rocketmq.producer.send-message-timeout` 默认值相同。
const SEND_TIMEOUT_MILLIS: u64 = 3_000;

struct RocketMqPublisher {
    topic: String,
    producer: DefaultMQProducer,
    // 保持订阅与客户端运行时存活
    _consumer: DefaultMQPushConsumer,
    _runtime: Arc<ClientRuntime>,
    _context: rocketmq_runtime::RuntimeContext,
}

/// 类型擦除后的发布端，见 `Publisher::RocketMq`。
pub(in crate::push) trait Publish: Send + Sync {
    fn publish<'a>(
        &'a self,
        kind: Kind,
        message: &'a PushMessage,
    ) -> Pin<Box<dyn Future<Output = crate::Result<()>> + Send + 'a>>;
}

impl Publish for RocketMqPublisher {
    fn publish<'a>(
        &'a self,
        kind: Kind,
        message: &'a PushMessage,
    ) -> Pin<Box<dyn Future<Output = crate::Result<()>> + Send + 'a>> {
        Box::pin(self.send(kind, message))
    }
}

impl RocketMqPublisher {
    async fn send(&self, kind: Kind, message: &PushMessage) -> crate::Result<()> {
        let mut builder = Message::builder()
            .topic(self.topic.as_str())
            .body(encode(kind, Envelope::Plain, message).into_bytes());
        if let Some(tenant) = message.tenant_id {
            builder = builder
                .raw_property(HEADER_TENANT_ID, tenant.to_string())
                .map_err(crate::Error::internal)?;
        }
        let message = builder.build().map_err(crate::Error::internal)?;
        self.producer
            .send_with_timeout(message, SEND_TIMEOUT_MILLIS)
            .await
            .map_err(crate::Error::internal)?;
        Ok(())
    }
}

/// 把消费到的消息交给推送中心投递。
struct Listener {
    hub: PushHub,
    kind: Kind,
}

impl MessageListenerConcurrently for Listener {
    fn consume_message(
        &self,
        messages: &[&MessageExt],
        _context: &ConsumeConcurrentlyContext,
    ) -> rocketmq_client_rust::ClientResult<ConsumeConcurrentlyStatus> {
        for message in messages {
            let tenant = message
                .properties()
                .iter()
                .find(|(key, _)| key.as_str() == HEADER_TENANT_ID)
                .map(|(_, value)| value.as_str().to_owned());
            if let Some(body) = message.body() {
                receive(
                    &self.hub,
                    self.kind,
                    Envelope::Plain,
                    ROCKETMQ,
                    &body,
                    tenant.as_deref(),
                );
            }
        }
        // 不合法的消息已记日志，同样确认，避免重复投递
        Ok(ConsumeConcurrentlyStatus::ConsumeSuccess)
    }
}

pub(in crate::push) async fn start(
    hub: &PushHub,
    kind: Kind,
    names: &SenderNames,
    brokers: &PushBrokers,
) -> Result<Publisher, PushSenderError> {
    for (setting, value) in [
        ("topic", &names.topic),
        ("consumer_group", &names.consumer_group),
    ] {
        if value.is_empty() {
            return Err(PushSenderError::InvalidSetting {
                sender: ROCKETMQ,
                setting,
            });
        }
    }
    let name_server = brokers
        .rocketmq_name_server
        .clone()
        .filter(|server| !server.is_empty())
        .unwrap_or_else(|| DEFAULT_NAME_SERVER.to_owned());
    let connect = |error: &dyn std::fmt::Display| PushSenderError::connect(ROCKETMQ, error);
    let context = rocketmq_runtime::RuntimeContext::try_from_current("yudao-push")
        .map_err(|error| connect(&error))?;
    let runtime = ClientRuntime::try_new(
        context.service_context("rocketmq-client"),
        ClientRuntimeConfig::default(),
        TelemetryHandle::noop(),
    )
    .map_err(|error| connect(&error))?;

    let mut producer = DefaultMQProducer::builder(Arc::clone(&runtime))
        .producer_group(format!("{}_PRODUCER", names.topic))
        .name_server_addr(name_server.clone())
        .build();
    producer.start().await.map_err(|error| connect(&error))?;

    let mut consumer = DefaultMQPushConsumer::builder(Arc::clone(&runtime))
        .consumer_group(names.consumer_group.clone())
        .name_server_addr(name_server)
        .message_model(MessageModel::Broadcasting)
        .build();
    consumer
        .subscribe(names.topic.as_str(), "*")
        .await
        .map_err(|error| connect(&error))?;
    consumer.register_message_listener_concurrently(Listener {
        hub: hub.clone(),
        kind,
    });
    consumer.start().await.map_err(|error| connect(&error))?;
    tracing::info!(
        kind = kind.label(),
        topic = names.topic,
        consumer_group = names.consumer_group,
        "[push] RocketMQ 发送器已订阅（广播）"
    );
    Ok(Publisher::RocketMq(Box::new(RocketMqPublisher {
        topic: names.topic.clone(),
        producer,
        _consumer: consumer,
        _runtime: runtime,
        _context: context,
    })))
}
