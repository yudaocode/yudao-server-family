//! RocketMQ（特性 `mq-rocketmq`），对应 Java `RocketMQWebSocketMessageSender`/`RocketMQSseMessageSender`
//! 使用的 `RocketMQTemplate` 与 `@RocketMQMessageListener`：
//! - 同步发送到 `topic`（Java `rocketMQTemplate.syncSend`），消息体为调用方给的报文，带租户时加用户属性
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

use super::{HEADER_TENANT_ID, MqError, Outgoing, Receive};

/// 日志 target 沿用移动前的模块路径，已有的按模块过滤（如 `RUST_LOG`）不受目录调整影响。
const LOG_TARGET: &str = "yudao_framework::message_bus::rocketmq";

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

/// 类型擦除后的发布端：RocketMQ 客户端类型嵌套很深，擦除成 trait 对象，免得依赖本库的 crate 推导
/// `Send` 时超出递归上限。
pub(crate) trait Publish: Send + Sync {
    fn publish<'a>(
        &'a self,
        message: &'a Outgoing,
    ) -> Pin<Box<dyn Future<Output = crate::Result<()>> + Send + 'a>>;
}

impl Publish for RocketMqPublisher {
    fn publish<'a>(
        &'a self,
        message: &'a Outgoing,
    ) -> Pin<Box<dyn Future<Output = crate::Result<()>> + Send + 'a>> {
        Box::pin(self.send(message))
    }
}

impl RocketMqPublisher {
    async fn send(&self, message: &Outgoing) -> crate::Result<()> {
        let mut builder = Message::builder()
            .topic(self.topic.as_str())
            .body(message.payload.clone().into_bytes());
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

/// 把消费到的消息交给回调。
struct Listener {
    receive: Receive,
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
                (*self.receive)(&body, tenant.as_deref());
            }
        }
        // 不合法的消息由回调记日志，同样确认，避免重复投递
        Ok(ConsumeConcurrentlyStatus::ConsumeSuccess)
    }
}

/// 启动生产者与广播消费者，收到的报文交给 `receive`。`scope` 只用于日志。
pub(crate) async fn connect(
    name_server: Option<&str>,
    topic: &str,
    consumer_group: &str,
    scope: &'static str,
    receive: Receive,
) -> Result<Box<dyn Publish>, MqError> {
    for (setting, value) in [("topic", topic), ("consumer_group", consumer_group)] {
        if value.is_empty() {
            return Err(MqError::InvalidSetting {
                broker: ROCKETMQ,
                setting,
            });
        }
    }
    let name_server = name_server
        .filter(|server| !server.is_empty())
        .unwrap_or(DEFAULT_NAME_SERVER)
        .to_owned();
    let connect = |error: &dyn std::fmt::Display| MqError::connect(ROCKETMQ, error);
    let context = rocketmq_runtime::RuntimeContext::try_from_current("yudao-push")
        .map_err(|error| connect(&error))?;
    let runtime = ClientRuntime::try_new(
        context.service_context("rocketmq-client"),
        ClientRuntimeConfig::default(),
        TelemetryHandle::noop(),
    )
    .map_err(|error| connect(&error))?;

    let mut producer = DefaultMQProducer::builder(Arc::clone(&runtime))
        .producer_group(format!("{topic}_PRODUCER"))
        .name_server_addr(name_server.clone())
        .build();
    producer.start().await.map_err(|error| connect(&error))?;

    let mut consumer = DefaultMQPushConsumer::builder(Arc::clone(&runtime))
        .consumer_group(consumer_group.to_owned())
        .name_server_addr(name_server)
        .message_model(MessageModel::Broadcasting)
        .build();
    consumer
        .subscribe(topic, "*")
        .await
        .map_err(|error| connect(&error))?;
    consumer.register_message_listener_concurrently(Listener { receive });
    consumer.start().await.map_err(|error| connect(&error))?;
    tracing::info!(
        target: LOG_TARGET,
        kind = scope,
        topic,
        consumer_group,
        "[message_bus] RocketMQ 发送器已订阅（广播）"
    );
    Ok(Box::new(RocketMqPublisher {
        topic: topic.to_owned(),
        producer,
        _consumer: consumer,
        _runtime: runtime,
        _context: context,
    }))
}
