//! 多实例推送的消息总线，对应 Java `yudao.websocket.sender-type` 与 `yudao.sse.sender-type`
//! 的 `redis`、`kafka`、`rabbitmq`、`rocketmq` 发送器。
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

// 编解码不依赖传输，总是编译并由单元测试对照 Java 报文；没有编入任何总线发送器时只有测试使用
#![cfg_attr(
    not(any(
        feature = "ws-redis",
        feature = "mq-kafka",
        feature = "mq-rabbitmq",
        feature = "mq-rocketmq"
    )),
    allow(dead_code)
)]

use std::collections::BTreeMap;

#[cfg(feature = "ws-redis")]
use futures_util::StreamExt;
use serde::{Deserialize, Deserializer, Serialize};

use super::PushHub;
use crate::json::JsonLong;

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
    fn not_compiled(self) -> PushSenderError {
        PushSenderError::NotCompiled {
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
    pub(super) fn with_prefix(prefix: &str) -> Self {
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
pub struct PushBrokers {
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
pub enum PushSenderError {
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

impl PushSenderError {
    pub(super) fn connect(sender: &'static str, error: impl std::fmt::Display) -> Self {
        Self::Connect {
            sender,
            reason: error.to_string(),
        }
    }
}

/// 推送的两类长连接。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    WebSocket,
    Sse,
}

impl Kind {
    pub(super) fn label(self) -> &'static str {
        match self {
            Self::WebSocket => "websocket",
            Self::Sse => "sse",
        }
    }

    /// `AbstractRedisChannelMessage#getChannel`：消息类的简单类名。
    pub fn redis_channel(self) -> &'static str {
        match self {
            Self::WebSocket => "RedisWebSocketMessage",
            Self::Sse => "RedisSseMessage",
        }
    }

    /// Spring Kafka `JsonSerializer` 写入的 `__TypeId__`。
    #[cfg_attr(not(feature = "mq-kafka"), allow(dead_code))]
    pub(super) fn kafka_type_id(self) -> &'static str {
        match self {
            Self::WebSocket => {
                "cn.iocoder.yudao.framework.websocket.core.sender.kafka.KafkaWebSocketMessage"
            }
            Self::Sse => "cn.iocoder.yudao.framework.sse.core.message.SseMessage",
        }
    }

    /// Spring AMQP `Jackson2JsonMessageConverter` 写入的 `__TypeId__`。
    #[cfg_attr(not(feature = "mq-rabbitmq"), allow(dead_code))]
    pub(super) fn rabbitmq_type_id(self) -> &'static str {
        match self {
            Self::WebSocket => {
                "cn.iocoder.yudao.framework.websocket.core.sender.rabbitmq.RabbitMQWebSocketMessage"
            }
            Self::Sse => "cn.iocoder.yudao.framework.sse.core.message.SseMessage",
        }
    }
}

/// 租户请求头，对应 Java `TenantRedisMessageInterceptor` 等写入的 `tenant-id`。
pub(super) const HEADER_TENANT_ID: &str = "tenant-id";

/// 一条推送，对应 Java `WebSocketPushMessage` 与 `SseMessage`。
///
/// `tenant_id` 为空时 Java 视为系统级广播（不过滤租户）；Rust 发出的消息总带租户，只在收到
/// 其它实例（如 Java）的消息时出现空租户。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PushMessage {
    /// WebSocket 的 `sessionId` 或 SSE 的 `connectionId`。
    pub target_id: Option<String>,
    pub user_type: Option<i32>,
    pub user_id: Option<i64>,
    pub message_type: Option<String>,
    pub message_content: Option<String>,
    pub event_id: Option<String>,
    pub tenant_id: Option<i64>,
    pub timestamp: Option<i64>,
}

impl PushMessage {
    /// 本实例发起的推送：补事件编号（`IdUtil.fastSimpleUUID`）与毫秒时间戳。
    pub(super) fn new(
        user_type: i16,
        user_id: Option<i64>,
        tenant_id: i64,
        message_type: &str,
        content: String,
    ) -> Self {
        Self {
            target_id: None,
            user_type: Some(i32::from(user_type)),
            user_id,
            message_type: Some(message_type.to_owned()),
            message_content: Some(content),
            event_id: Some(uuid::Uuid::new_v4().simple().to_string()),
            tenant_id: Some(tenant_id),
            timestamp: Some(crate::time::to_epoch_millis(crate::time::now())),
        }
    }

    fn tenant_headers(&self) -> BTreeMap<&'static str, String> {
        self.tenant_id
            .map(|tenant| (HEADER_TENANT_ID, tenant.to_string()))
            .into_iter()
            .collect()
    }
}

/// 报文外层：Redis 的 Java 消息类继承 `AbstractRedisMessage`（带 `headers`），MQ 的不带。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum Envelope {
    Redis,
    /// Kafka、RabbitMQ、RocketMQ。
    #[cfg_attr(
        not(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq")),
        allow(dead_code)
    )]
    Plain,
}

/// Java `RedisWebSocketMessage` / `KafkaWebSocketMessage` 等的字段与顺序；空值输出 `null`
/// （Spring 主 `ObjectMapper` 不省略空值），`Long` 按 `NumberSerializer` 输出。
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct WebSocketWire<'a> {
    #[serde(skip_serializing_if = "Option::is_none")]
    headers: Option<BTreeMap<&'static str, String>>,
    session_id: Option<&'a str>,
    user_type: Option<i32>,
    user_id: Option<JsonLong>,
    message_type: Option<&'a str>,
    message_content: Option<&'a str>,
    event_id: Option<&'a str>,
    tenant_id: Option<JsonLong>,
    timestamp: Option<JsonLong>,
}

/// Java `SseMessage`。
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct SseWire<'a> {
    connection_id: Option<&'a str>,
    user_type: Option<i32>,
    user_id: Option<JsonLong>,
    message_type: Option<&'a str>,
    message_content: Option<&'a str>,
    event_id: Option<&'a str>,
    tenant_id: Option<JsonLong>,
    timestamp: Option<JsonLong>,
}

/// Java `RedisSseMessage`。
#[derive(Serialize)]
struct RedisSseWire<'a> {
    headers: BTreeMap<&'static str, String>,
    message: SseWire<'a>,
}

/// 编码为总线报文。
pub(super) fn encode(kind: Kind, envelope: Envelope, message: &PushMessage) -> String {
    let json = match kind {
        Kind::WebSocket => serde_json::to_string(&WebSocketWire {
            headers: (envelope == Envelope::Redis).then(|| message.tenant_headers()),
            session_id: message.target_id.as_deref(),
            user_type: message.user_type,
            user_id: message.user_id.map(JsonLong),
            message_type: message.message_type.as_deref(),
            message_content: message.message_content.as_deref(),
            event_id: message.event_id.as_deref(),
            tenant_id: message.tenant_id.map(JsonLong),
            timestamp: message.timestamp.map(JsonLong),
        }),
        Kind::Sse => {
            let wire = SseWire {
                connection_id: message.target_id.as_deref(),
                user_type: message.user_type,
                user_id: message.user_id.map(JsonLong),
                message_type: message.message_type.as_deref(),
                message_content: message.message_content.as_deref(),
                event_id: message.event_id.as_deref(),
                tenant_id: message.tenant_id.map(JsonLong),
                timestamp: message.timestamp.map(JsonLong),
            };
            match envelope {
                Envelope::Redis => serde_json::to_string(&RedisSseWire {
                    headers: message.tenant_headers(),
                    message: wire,
                }),
                Envelope::Plain => serde_json::to_string(&wire),
            }
        }
    };
    // 只含字符串与整数，序列化不会失败
    json.unwrap_or_default()
}

/// 收到的报文。与 Jackson 一样忽略未知字段；`Long`/`Integer` 接受数字或数字字符串。
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct WireIn {
    #[serde(default)]
    headers: Option<BTreeMap<String, Option<String>>>,
    #[serde(default)]
    session_id: Option<String>,
    #[serde(default)]
    connection_id: Option<String>,
    #[serde(default, deserialize_with = "lenient_long")]
    user_type: Option<i64>,
    #[serde(default, deserialize_with = "lenient_long")]
    user_id: Option<i64>,
    #[serde(default)]
    message_type: Option<String>,
    #[serde(default)]
    message_content: Option<String>,
    #[serde(default)]
    event_id: Option<String>,
    #[serde(default, deserialize_with = "lenient_long")]
    tenant_id: Option<i64>,
    #[serde(default, deserialize_with = "lenient_long")]
    timestamp: Option<i64>,
}

/// Java `RedisSseMessage` 的外层。
#[derive(Deserialize)]
struct RedisSseIn {
    #[serde(default)]
    message: Option<WireIn>,
}

fn lenient_long<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Option<i64>, D::Error> {
    use serde::de::Error as _;
    match Option::<serde_json::Value>::deserialize(deserializer)? {
        None | Some(serde_json::Value::Null) => Ok(None),
        Some(serde_json::Value::Number(number)) => number
            .as_i64()
            .map(Some)
            .ok_or_else(|| D::Error::custom("不是整数")),
        Some(serde_json::Value::String(text)) if text.is_empty() => Ok(None),
        Some(serde_json::Value::String(text)) => text
            .parse()
            .map(Some)
            .map_err(|_| D::Error::custom("不是整数")),
        Some(_) => Err(D::Error::custom("不是整数")),
    }
}

/// 解码总线报文。`header_tenant` 是传输层的 `tenant-id` 头（Kafka、RabbitMQ、RocketMQ）。
///
/// WebSocket 消息体没有租户时用租户头（Java WebSocket 消费者取 MQ 租户拦截器恢复的上下文租户）；
/// Java SSE 只看消息体，这里同样不回退。
pub(super) fn decode(
    kind: Kind,
    envelope: Envelope,
    payload: &[u8],
    header_tenant: Option<&str>,
) -> Result<PushMessage, String> {
    let wire = match (kind, envelope) {
        (Kind::Sse, Envelope::Redis) => serde_json::from_slice::<RedisSseIn>(payload)
            .map_err(|error| error.to_string())?
            .message
            .ok_or_else(|| "缺少 message".to_owned())?,
        _ => serde_json::from_slice::<WireIn>(payload).map_err(|error| error.to_string())?,
    };
    let user_type = wire
        .user_type
        .map(i32::try_from)
        .transpose()
        .map_err(|_| "userType 超出范围".to_owned())?;
    let mut tenant_id = wire.tenant_id;
    if kind == Kind::WebSocket && tenant_id.is_none() {
        let header = wire
            .headers
            .as_ref()
            .and_then(|headers| headers.get(HEADER_TENANT_ID).cloned().flatten());
        tenant_id = header
            .as_deref()
            .or(header_tenant)
            .filter(|value| !value.is_empty())
            .and_then(|value| value.parse().ok());
    }
    Ok(PushMessage {
        target_id: match kind {
            Kind::WebSocket => wire.session_id,
            Kind::Sse => wire.connection_id,
        },
        user_type,
        user_id: wire.user_id,
        message_type: wire.message_type,
        message_content: wire.message_content,
        event_id: wire.event_id,
        tenant_id,
        timestamp: wire.timestamp,
    })
}

/// 收到一条总线报文：解码后投递本实例的连接。报文不合法时只记日志（不记内容）。
pub(super) fn receive(
    hub: &PushHub,
    kind: Kind,
    envelope: Envelope,
    sender: &'static str,
    payload: &[u8],
    header_tenant: Option<&str>,
) {
    match decode(kind, envelope, payload, header_tenant) {
        Ok(message) => {
            let delivered = hub.deliver(kind, &message);
            tracing::debug!(
                kind = kind.label(),
                sender,
                delivered,
                event_id = message.event_id.as_deref().unwrap_or_default(),
                "[push] 收到总线消息"
            );
        }
        Err(reason) => tracing::warn!(
            kind = kind.label(),
            sender,
            bytes = payload.len(),
            reason,
            "[push] 总线消息不合法，已忽略"
        ),
    }
}

/// 订阅断开后的重连间隔（RocketMQ 客户端自己重连，不用它）。
#[cfg(any(feature = "ws-redis", feature = "mq-kafka", feature = "mq-rabbitmq"))]
pub(super) const RECONNECT_DELAY: std::time::Duration = std::time::Duration::from_secs(1);

/// 一种长连接的发布端。
pub(super) enum Publisher {
    #[cfg(feature = "ws-redis")]
    Redis(::redis::aio::ConnectionManager),
    #[cfg(feature = "mq-kafka")]
    Kafka(Box<super::kafka::KafkaPublisher>),
    #[cfg(feature = "mq-rabbitmq")]
    RabbitMq(Box<super::rabbitmq::RabbitMqPublisher>),
    /// RocketMQ 客户端类型嵌套很深，擦除成 trait 对象，免得依赖本库的 crate 推导
    /// `Send` 时超出递归上限。
    #[cfg(feature = "mq-rocketmq")]
    RocketMq(Box<dyn super::rocketmq::Publish>),
}

impl Publisher {
    pub(super) async fn publish(&self, kind: Kind, message: &PushMessage) -> crate::Result<()> {
        #[cfg(not(any(
            feature = "ws-redis",
            feature = "mq-kafka",
            feature = "mq-rabbitmq",
            feature = "mq-rocketmq"
        )))]
        let _ = (kind, message);
        match *self {
            #[cfg(feature = "ws-redis")]
            Self::Redis(ref connection) => {
                let payload = encode(kind, Envelope::Redis, message);
                let mut connection = connection.clone();
                let _receivers: i64 = ::redis::cmd("PUBLISH")
                    .arg(kind.redis_channel())
                    .arg(payload)
                    .query_async(&mut connection)
                    .await?;
                Ok(())
            }
            #[cfg(feature = "mq-kafka")]
            Self::Kafka(ref publisher) => publisher.publish(kind, message).await,
            #[cfg(feature = "mq-rabbitmq")]
            Self::RabbitMq(ref publisher) => publisher.publish(kind, message).await,
            #[cfg(feature = "mq-rocketmq")]
            Self::RocketMq(ref publisher) => publisher.publish(kind, message).await,
        }
    }
}

/// 连接一种发送器：建立发布端，订阅总线并在后台投递。订阅在返回前已生效。
pub(super) async fn start(
    hub: &PushHub,
    kind: Kind,
    sender: SenderType,
    names: &SenderNames,
    brokers: &PushBrokers,
) -> Result<Publisher, PushSenderError> {
    #[cfg(not(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq")))]
    let _ = names;
    #[cfg(not(any(
        feature = "ws-redis",
        feature = "mq-kafka",
        feature = "mq-rabbitmq",
        feature = "mq-rocketmq"
    )))]
    let _ = (hub, kind, brokers);
    match sender {
        SenderType::Local => unreachable!("本地发送器不经过总线"),
        SenderType::Redis => {
            #[cfg(feature = "ws-redis")]
            return start_redis(hub, kind, brokers).await;
            #[cfg(not(feature = "ws-redis"))]
            Err(sender.not_compiled())
        }
        SenderType::Kafka => {
            #[cfg(feature = "mq-kafka")]
            return super::kafka::start(hub, kind, names, brokers).await;
            #[cfg(not(feature = "mq-kafka"))]
            Err(sender.not_compiled())
        }
        SenderType::RabbitMq => {
            #[cfg(feature = "mq-rabbitmq")]
            return super::rabbitmq::start(hub, kind, names, brokers).await;
            #[cfg(not(feature = "mq-rabbitmq"))]
            Err(sender.not_compiled())
        }
        SenderType::RocketMq => {
            #[cfg(feature = "mq-rocketmq")]
            return super::rocketmq::start(hub, kind, names, brokers).await;
            #[cfg(not(feature = "mq-rocketmq"))]
            Err(sender.not_compiled())
        }
    }
}

#[cfg(feature = "ws-redis")]
const REDIS: &str = "redis";

#[cfg(feature = "ws-redis")]
async fn start_redis(
    hub: &PushHub,
    kind: Kind,
    brokers: &PushBrokers,
) -> Result<Publisher, PushSenderError> {
    let url = brokers
        .redis_url
        .as_deref()
        .filter(|url| !url.is_empty())
        .ok_or(PushSenderError::InvalidSetting {
            sender: REDIS,
            setting: "redis_url",
        })?;
    let client =
        ::redis::Client::open(url).map_err(|error| PushSenderError::connect(REDIS, error))?;
    let publisher = ::redis::aio::ConnectionManager::new(client.clone())
        .await
        .map_err(|error| PushSenderError::connect(REDIS, error))?;
    let pubsub = redis_subscribe(&client, kind)
        .await
        .map_err(|error| PushSenderError::connect(REDIS, error))?;
    tokio::spawn(run_redis_subscriber(hub.clone(), client, kind, pubsub));
    tracing::info!(
        kind = kind.label(),
        channel = kind.redis_channel(),
        "[push] Redis 发送器已订阅"
    );
    Ok(Publisher::Redis(publisher))
}

#[cfg(feature = "ws-redis")]
async fn redis_subscribe(
    client: &::redis::Client,
    kind: Kind,
) -> ::redis::RedisResult<::redis::aio::PubSub> {
    let mut pubsub = client.get_async_pubsub().await?;
    pubsub.subscribe(kind.redis_channel()).await?;
    Ok(pubsub)
}

/// 订阅循环：连接断开后每隔 [`RECONNECT_DELAY`] 重新订阅（断开期间的消息丢失，与 Java 的
/// Redis Pub/Sub 相同）。
#[cfg(feature = "ws-redis")]
async fn run_redis_subscriber(
    hub: PushHub,
    client: ::redis::Client,
    kind: Kind,
    first: ::redis::aio::PubSub,
) {
    let mut next = Some(first);
    loop {
        let pubsub = match next.take() {
            Some(pubsub) => pubsub,
            None => match redis_subscribe(&client, kind).await {
                Ok(pubsub) => {
                    tracing::info!(kind = kind.label(), "[push] Redis 订阅已恢复");
                    pubsub
                }
                Err(error) => {
                    tracing::warn!(kind = kind.label(), %error, "[push] Redis 重新订阅失败");
                    tokio::time::sleep(RECONNECT_DELAY).await;
                    continue;
                }
            },
        };
        let mut stream = pubsub.into_on_message();
        while let Some(message) = stream.next().await {
            receive(
                &hub,
                kind,
                Envelope::Redis,
                REDIS,
                message.get_payload_bytes(),
                None,
            );
        }
        tracing::warn!(kind = kind.label(), "[push] Redis 订阅连接断开，准备重连");
        tokio::time::sleep(RECONNECT_DELAY).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn message() -> PushMessage {
        PushMessage {
            target_id: None,
            user_type: Some(2),
            user_id: None,
            message_type: Some("notice-push".into()),
            message_content: Some(r#"{"id":1}"#.into()),
            event_id: Some("e1".into()),
            tenant_id: Some(1),
            timestamp: Some(1_700_000_000_000),
        }
    }

    #[test]
    fn sender_type_is_case_insensitive() {
        assert_eq!(SenderType::parse("Redis"), Some(SenderType::Redis));
        assert_eq!(SenderType::parse("ROCKETMQ"), Some(SenderType::RocketMq));
        assert_eq!(SenderType::parse("mqtt"), None);
    }

    /// `fixtures/` 下的报文与 Java 消息类经 Spring 风格 `ObjectMapper` 序列化的结果逐字段一致
    /// （用 9be291b8 的消息类源码离线核对，见 `rust/AGENTS.md` 第 12 节）；这里要求 Rust 逐字节输出相同报文。
    #[test]
    fn encodes_like_java() {
        let big = PushMessage {
            user_id: Some(9_007_199_254_740_993),
            ..message()
        };
        let cases = [
            (
                Kind::WebSocket,
                Envelope::Redis,
                message(),
                include_str!("fixtures/ws-redis.json"),
            ),
            (
                Kind::WebSocket,
                Envelope::Plain,
                message(),
                include_str!("fixtures/ws-plain.json"),
            ),
            (
                Kind::Sse,
                Envelope::Redis,
                message(),
                include_str!("fixtures/sse-redis.json"),
            ),
            (
                Kind::Sse,
                Envelope::Plain,
                message(),
                include_str!("fixtures/sse-plain.json"),
            ),
            (
                Kind::WebSocket,
                Envelope::Redis,
                big.clone(),
                include_str!("fixtures/ws-redis-big.json"),
            ),
            (
                Kind::WebSocket,
                Envelope::Plain,
                big.clone(),
                include_str!("fixtures/ws-plain-big.json"),
            ),
            (
                Kind::Sse,
                Envelope::Redis,
                big.clone(),
                include_str!("fixtures/sse-redis-big.json"),
            ),
            (
                Kind::Sse,
                Envelope::Plain,
                big,
                include_str!("fixtures/sse-plain-big.json"),
            ),
        ];
        for (kind, envelope, message, expected) in cases {
            assert_eq!(
                encode(kind, envelope, &message),
                expected.trim(),
                "{kind:?} {envelope:?}"
            );
            assert_eq!(
                decode(kind, envelope, expected.as_bytes(), None).unwrap(),
                message
            );
        }
    }

    #[test]
    fn round_trips_every_envelope() {
        for kind in [Kind::WebSocket, Kind::Sse] {
            for envelope in [Envelope::Redis, Envelope::Plain] {
                let original = PushMessage {
                    target_id: Some("abc".into()),
                    user_id: Some(9_007_199_254_740_993),
                    ..message()
                };
                let decoded = decode(
                    kind,
                    envelope,
                    encode(kind, envelope, &original).as_bytes(),
                    None,
                )
                .unwrap();
                assert_eq!(decoded, original);
            }
        }
    }

    #[test]
    fn websocket_falls_back_to_tenant_header() {
        let payload = br#"{"headers":{"tenant-id":"7"},"userType":2,"messageType":"t","messageContent":"{}","unknown":1}"#;
        let decoded = decode(Kind::WebSocket, Envelope::Redis, payload, None).unwrap();
        assert_eq!(decoded.tenant_id, Some(7));
        let plain = br#"{"userType":"2","userId":"3","tenantId":null}"#;
        let decoded = decode(Kind::WebSocket, Envelope::Plain, plain, Some("8")).unwrap();
        assert_eq!(
            (decoded.user_type, decoded.user_id, decoded.tenant_id),
            (Some(2), Some(3), Some(8))
        );
        // SSE 与 Java 一样只看消息体
        let decoded = decode(Kind::Sse, Envelope::Plain, plain, Some("8")).unwrap();
        assert_eq!(decoded.tenant_id, None);
    }

    #[test]
    fn rejects_malformed_payloads() {
        assert!(decode(Kind::WebSocket, Envelope::Plain, b"not json", None).is_err());
        assert!(decode(Kind::Sse, Envelope::Redis, br#"{"headers":{}}"#, None).is_err());
        assert!(decode(Kind::WebSocket, Envelope::Plain, br#"{"userId":1.5}"#, None).is_err());
        assert!(
            decode(
                Kind::WebSocket,
                Envelope::Plain,
                br#"{"userType":4294967296}"#,
                None
            )
            .is_err()
        );
    }
}
