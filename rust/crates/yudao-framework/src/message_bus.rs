//! 多实例的消息总线（私有模块，WebSocket 与 SSE 共用），对应 Java `yudao.websocket.sender-type`
//! 与 `yudao.sse.sender-type` 的 `redis`、`kafka`、`rabbitmq`、`rocketmq` 发送器。
//!
//! 本模块不依赖连接表：收到的消息经 [`Deliver`] 回调交给 `websocket`、`sse` 的发送器投递。公开的
//! 类型（[`SenderType`]、[`SenderNames`]、[`SenderBrokers`]、[`SenderError`]）由这两个模块重新导出。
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
use std::sync::{Arc, OnceLock};

#[cfg(feature = "ws-redis")]
use futures_util::StreamExt;
use serde::{Deserialize, Deserializer, Serialize};

use crate::Error;
use crate::json::JsonLong;

#[cfg(feature = "mq-kafka")]
mod kafka;
#[cfg(feature = "mq-rabbitmq")]
mod rabbitmq;
#[cfg(feature = "mq-rocketmq")]
mod rocketmq;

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

impl SenderError {
    pub(crate) fn connect(sender: &'static str, error: impl std::fmt::Display) -> Self {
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
    pub(crate) fn label(self) -> &'static str {
        match self {
            Self::WebSocket => "websocket",
            Self::Sse => "sse",
        }
    }

    /// `AbstractRedisChannelMessage#getChannel`：消息类的简单类名。
    #[cfg_attr(not(feature = "ws-redis"), allow(dead_code))]
    pub fn redis_channel(self) -> &'static str {
        match self {
            Self::WebSocket => "RedisWebSocketMessage",
            Self::Sse => "RedisSseMessage",
        }
    }

    /// Spring Kafka `JsonSerializer` 写入的 `__TypeId__`。
    #[cfg_attr(not(feature = "mq-kafka"), allow(dead_code))]
    pub(crate) fn kafka_type_id(self) -> &'static str {
        match self {
            Self::WebSocket => {
                "cn.iocoder.yudao.framework.websocket.core.sender.kafka.KafkaWebSocketMessage"
            }
            Self::Sse => "cn.iocoder.yudao.framework.sse.core.message.SseMessage",
        }
    }

    /// Spring AMQP `Jackson2JsonMessageConverter` 写入的 `__TypeId__`。
    #[cfg_attr(not(feature = "mq-rabbitmq"), allow(dead_code))]
    pub(crate) fn rabbitmq_type_id(self) -> &'static str {
        match self {
            Self::WebSocket => {
                "cn.iocoder.yudao.framework.websocket.core.sender.rabbitmq.RabbitMQWebSocketMessage"
            }
            Self::Sse => "cn.iocoder.yudao.framework.sse.core.message.SseMessage",
        }
    }
}

/// 租户请求头，对应 Java `TenantRedisMessageInterceptor` 等写入的 `tenant-id`。
pub(crate) const HEADER_TENANT_ID: &str = "tenant-id";

/// 一条推送，对应 Java `WebSocketPushMessage` 与 `SseMessage`。
///
/// `tenant_id` 为空时 Java 视为系统级广播（不过滤租户）；Rust 发出的消息总带租户，只在收到
/// 其它实例（如 Java）的消息时出现空租户。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct BusMessage {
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

impl BusMessage {
    /// 本实例发起的推送：补事件编号（`IdUtil.fastSimpleUUID`）与毫秒时间戳。
    pub(crate) fn new(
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
pub(crate) enum Envelope {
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
pub(crate) fn encode(kind: Kind, envelope: Envelope, message: &BusMessage) -> String {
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
pub(crate) fn decode(
    kind: Kind,
    envelope: Envelope,
    payload: &[u8],
    header_tenant: Option<&str>,
) -> Result<BusMessage, String> {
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
    Ok(BusMessage {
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
pub(crate) fn receive(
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
                kind = kind.label(),
                sender,
                delivered,
                event_id = message.event_id.as_deref().unwrap_or_default(),
                "[message_bus] 收到总线消息"
            );
        }
        Err(reason) => tracing::warn!(
            kind = kind.label(),
            sender,
            bytes = payload.len(),
            reason,
            "[message_bus] 总线消息不合法，已忽略"
        ),
    }
}

/// 订阅断开后的重连间隔（RocketMQ 客户端自己重连，不用它）。
#[cfg(any(feature = "ws-redis", feature = "mq-kafka", feature = "mq-rabbitmq"))]
pub(crate) const RECONNECT_DELAY: std::time::Duration = std::time::Duration::from_secs(1);

/// 一种长连接的发布端。
pub(crate) enum Publisher {
    #[cfg(feature = "ws-redis")]
    Redis(::redis::aio::ConnectionManager),
    #[cfg(feature = "mq-kafka")]
    Kafka(Box<kafka::KafkaPublisher>),
    #[cfg(feature = "mq-rabbitmq")]
    RabbitMq(Box<rabbitmq::RabbitMqPublisher>),
    /// RocketMQ 客户端类型嵌套很深，擦除成 trait 对象，免得依赖本库的 crate 推导
    /// `Send` 时超出递归上限。
    #[cfg(feature = "mq-rocketmq")]
    RocketMq(Box<dyn rocketmq::Publish>),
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
pub(crate) async fn start(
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
            return start_redis(kind, brokers, deliver).await;
            #[cfg(not(feature = "ws-redis"))]
            Err(sender.not_compiled())
        }
        SenderType::Kafka => {
            #[cfg(feature = "mq-kafka")]
            return kafka::start(&deliver, kind, names, brokers).await;
            #[cfg(not(feature = "mq-kafka"))]
            Err(sender.not_compiled())
        }
        SenderType::RabbitMq => {
            #[cfg(feature = "mq-rabbitmq")]
            return rabbitmq::start(&deliver, kind, names, brokers).await;
            #[cfg(not(feature = "mq-rabbitmq"))]
            Err(sender.not_compiled())
        }
        SenderType::RocketMq => {
            #[cfg(feature = "mq-rocketmq")]
            return rocketmq::start(&deliver, kind, names, brokers).await;
            #[cfg(not(feature = "mq-rocketmq"))]
            Err(sender.not_compiled())
        }
    }
}

#[cfg(feature = "ws-redis")]
const REDIS: &str = "redis";

#[cfg(feature = "ws-redis")]
async fn start_redis(
    kind: Kind,
    brokers: &SenderBrokers,
    deliver: Deliver,
) -> std::result::Result<Publisher, SenderError> {
    let url = brokers
        .redis_url
        .as_deref()
        .filter(|url| !url.is_empty())
        .ok_or(SenderError::InvalidSetting {
            sender: REDIS,
            setting: "redis_url",
        })?;
    let client = ::redis::Client::open(url).map_err(|error| SenderError::connect(REDIS, error))?;
    let publisher = ::redis::aio::ConnectionManager::new(client.clone())
        .await
        .map_err(|error| SenderError::connect(REDIS, error))?;
    let pubsub = redis_subscribe(&client, kind)
        .await
        .map_err(|error| SenderError::connect(REDIS, error))?;
    tokio::spawn(run_redis_subscriber(deliver, client, kind, pubsub));
    tracing::info!(
        kind = kind.label(),
        channel = kind.redis_channel(),
        "[message_bus] Redis 发送器已订阅"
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
    deliver: Deliver,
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
                    tracing::info!(kind = kind.label(), "[message_bus] Redis 订阅已恢复");
                    pubsub
                }
                Err(error) => {
                    tracing::warn!(kind = kind.label(), %error, "[message_bus] Redis 重新订阅失败");
                    tokio::time::sleep(RECONNECT_DELAY).await;
                    continue;
                }
            },
        };
        let mut stream = pubsub.into_on_message();
        while let Some(message) = stream.next().await {
            receive(
                &deliver,
                kind,
                Envelope::Redis,
                REDIS,
                message.get_payload_bytes(),
                None,
            );
        }
        tracing::warn!(
            kind = kind.label(),
            "[message_bus] Redis 订阅连接断开，准备重连"
        );
        tokio::time::sleep(RECONNECT_DELAY).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    use crate::connection::Connection;
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    use crate::sse::{SseConfig, SseMessageSender, SseOut};
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    use crate::websocket::{WebSocketConfig, WebSocketMessageSender, WsOut};
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    use std::time::Duration;
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    use tokio::sync::mpsc;

    fn message() -> BusMessage {
        BusMessage {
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
        let big = BusMessage {
            user_id: Some(9_007_199_254_740_993),
            ..message()
        };
        let cases = [
            (
                Kind::WebSocket,
                Envelope::Redis,
                message(),
                include_str!("message_bus/fixtures/ws-redis.json"),
            ),
            (
                Kind::WebSocket,
                Envelope::Plain,
                message(),
                include_str!("message_bus/fixtures/ws-plain.json"),
            ),
            (
                Kind::Sse,
                Envelope::Redis,
                message(),
                include_str!("message_bus/fixtures/sse-redis.json"),
            ),
            (
                Kind::Sse,
                Envelope::Plain,
                message(),
                include_str!("message_bus/fixtures/sse-plain.json"),
            ),
            (
                Kind::WebSocket,
                Envelope::Redis,
                big.clone(),
                include_str!("message_bus/fixtures/ws-redis-big.json"),
            ),
            (
                Kind::WebSocket,
                Envelope::Plain,
                big.clone(),
                include_str!("message_bus/fixtures/ws-plain-big.json"),
            ),
            (
                Kind::Sse,
                Envelope::Redis,
                big.clone(),
                include_str!("message_bus/fixtures/sse-redis-big.json"),
            ),
            (
                Kind::Sse,
                Envelope::Plain,
                big,
                include_str!("message_bus/fixtures/sse-plain-big.json"),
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
                let original = BusMessage {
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

    /// 等待下一条 WebSocket 文本帧。
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    async fn next_ws(rx: &mut mpsc::Receiver<WsOut>, millis: u64) -> Option<String> {
        match tokio::time::timeout(Duration::from_millis(millis), rx.recv()).await {
            Ok(Some(WsOut::Text(text))) => Some(text),
            _ => None,
        }
    }

    /// 测试用的 WebSocket、SSE 名称，带随机后缀，与其它运行互不干扰。
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    fn mq_test_names(unique: &str, suffix: &str) -> SenderNames {
        SenderNames::with_prefix(&format!("yudao-it-{unique}-{suffix}"))
    }

    /// 丢弃预热阶段的迟到消息，直到 500ms 内没有新消息。
    #[cfg(feature = "mq-rocketmq")]
    async fn drain<T>(rx: &mut mpsc::Receiver<T>) {
        while let Ok(Some(_)) = tokio::time::timeout(Duration::from_millis(500), rx.recv()).await {}
    }

    /// 两个实例（各一个 WebSocket、SSE 发送器）与实例 B 上的 WebSocket 连接队列。
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    struct Cluster {
        #[cfg_attr(not(feature = "mq-rabbitmq"), allow(dead_code))]
        a: WebSocketMessageSender,
        _b: WebSocketMessageSender,
        _sse: (SseMessageSender, SseMessageSender),
        names: SenderNames,
        on_b: mpsc::Receiver<WsOut>,
    }

    /// MQ 发送器的两实例往返：实例 A 发出的 WebSocket、SSE 消息到达实例 B（也回到 A 自己），
    /// 其它租户收不到。返回两个实例，供各 MQ 继续验证。`warm_up` 时先反复发送直到两个实例的
    /// 订阅都已生效（RocketMQ 广播消费者在重平衡完成前拉不到消息），再丢弃预热消息。
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    async fn mq_cluster_round_trip(
        sender: SenderType,
        brokers: &SenderBrokers,
        unique: &str,
        warm_up: bool,
    ) -> Cluster {
        let names = |suffix: &str| mq_test_names(unique, suffix);
        let ws_config = WebSocketConfig {
            sender,
            names: names("websocket"),
            ..WebSocketConfig::default()
        };
        let sse_config = SseConfig {
            enable: true,
            sender,
            names: names("sse"),
            ..SseConfig::default()
        };
        let a = WebSocketMessageSender::new(ws_config.clone(), Vec::new());
        let b = WebSocketMessageSender::new(ws_config, Vec::new());
        let sse_a = SseMessageSender::new(sse_config.clone());
        let sse_b = SseMessageSender::new(sse_config);
        for (ws, sse) in [(&a, &sse_a), (&b, &sse_b)] {
            ws.start(brokers).await.unwrap();
            sse.start(brokers).await.unwrap();
        }
        let who = |user_id, tenant_id| Connection {
            user_type: 2,
            user_id,
            tenant_id,
            client_id: None,
        };
        let (_, mut on_b) = b.register(who(1, 1));
        let (_, mut on_a) = a.register(who(3, 1));
        let (_, mut other_tenant) = a.register(who(2, 2));
        let (_, mut sse_on_b) = sse_b.register(who(1, 1)).unwrap();

        #[cfg(feature = "mq-rocketmq")]
        if warm_up {
            let (mut b_ready, mut a_ready, mut sse_ready) = (false, false, false);
            for _ in 0..90 {
                if !(b_ready && a_ready) {
                    a.send(2, None, 1, "mq-warm", "{}".into()).await.unwrap();
                }
                if !sse_ready {
                    sse_a
                        .send(2, Some(1), 1, "mq-warm", "{}".into())
                        .await
                        .unwrap();
                }
                tokio::time::sleep(Duration::from_millis(1_000)).await;
                b_ready = b_ready || on_b.try_recv().is_ok();
                a_ready = a_ready || on_a.try_recv().is_ok();
                sse_ready = sse_ready || sse_on_b.try_recv().is_ok();
                if b_ready && a_ready && sse_ready {
                    break;
                }
            }
            assert!(b_ready && a_ready && sse_ready, "订阅未在预热时间内生效");
            drain(&mut on_b).await;
            drain(&mut on_a).await;
            drain(&mut other_tenant).await;
            drain(&mut sse_on_b).await;
        }
        #[cfg(not(feature = "mq-rocketmq"))]
        let _ = warm_up;

        a.send(2, None, 1, "mq-test", r#"{"x":1}"#.into())
            .await
            .unwrap();
        let expected = r#"{"type":"mq-test","content":"{\"x\":1}"}"#;
        assert_eq!(next_ws(&mut on_b, 10_000).await.as_deref(), Some(expected));
        assert_eq!(next_ws(&mut on_a, 10_000).await.as_deref(), Some(expected));
        let event_id = sse_a
            .send(2, Some(1), 1, "mq-sse", "{}".into())
            .await
            .unwrap()
            .unwrap();
        assert_eq!(event_id.len(), 32);
        let event = tokio::time::timeout(Duration::from_secs(10), sse_on_b.recv())
            .await
            .unwrap();
        assert!(matches!(event, Some(SseOut::Event(_))));
        assert!(
            next_ws(&mut other_tenant, 300).await.is_none(),
            "其它租户不应收到"
        );
        Cluster {
            a,
            _b: b,
            _sse: (sse_a, sse_b),
            names: names("websocket"),
            on_b,
        }
    }

    /// Java 报文（消息体无租户，只有 `tenant-id` 头）注入总线后按头里的租户投递。
    #[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
    fn java_ws_payload(text: &str) -> String {
        format!(
            r#"{{"sessionId":null,"userType":2,"userId":null,"messageType":"java-push","messageContent":"{{\"text\":\"{text}\"}}","eventId":"0123456789abcdef0123456789abcdef","tenantId":null,"timestamp":1700000000000}}"#
        )
    }

    #[cfg(feature = "mq-rabbitmq")]
    #[tokio::test(flavor = "multi_thread")]
    #[ignore = "需要 YUDAO_TEST_RABBITMQ_URL 指向本地 RabbitMQ"]
    async fn rabbitmq_sender_spans_instances() {
        use lapin::options::BasicPublishOptions;
        use lapin::types::{AMQPValue, FieldTable, LongString, ShortString};

        let url = std::env::var("YUDAO_TEST_RABBITMQ_URL").unwrap();
        let brokers = SenderBrokers {
            rabbitmq_url: Some(url.clone()),
            ..SenderBrokers::default()
        };
        let unique = &uuid::Uuid::new_v4().simple().to_string()[..8];
        let Cluster {
            a, names, mut on_b, ..
        } = mq_cluster_round_trip(SenderType::RabbitMq, &brokers, unique, false).await;

        // 按 Spring AMQP 的属性发布 Java 报文
        let connection = lapin::Connection::connect(&url, lapin::ConnectionProperties::default())
            .await
            .unwrap();
        let channel = connection.create_channel().await.unwrap();
        let publish = |payload: String, tenant: Option<&str>| {
            let channel = channel.clone();
            let exchange = names.exchange.clone();
            let mut headers = FieldTable::default();
            headers.insert(
                ShortString::from("__TypeId__"),
                AMQPValue::LongString(LongString::from(Kind::WebSocket.rabbitmq_type_id())),
            );
            if let Some(tenant) = tenant {
                headers.insert(
                    ShortString::from("tenant-id"),
                    AMQPValue::LongString(LongString::from(tenant)),
                );
            }
            async move {
                channel
                    .basic_publish(
                        ShortString::from(exchange.as_str()),
                        ShortString::from(""),
                        BasicPublishOptions::default(),
                        payload.as_bytes(),
                        lapin::BasicProperties::default()
                            .with_content_type(ShortString::from("application/json"))
                            .with_headers(headers),
                    )
                    .await
                    .unwrap()
                    .await
                    .unwrap();
            }
        };
        publish(java_ws_payload("header"), Some("1")).await;
        let text = next_ws(&mut on_b, 10_000).await.unwrap();
        assert!(text.contains("header"), "{text}");
        // 非法报文只记日志，订阅继续
        publish("not json".into(), None).await;
        publish(java_ws_payload("after-bad"), Some("1")).await;
        let text = next_ws(&mut on_b, 10_000).await.unwrap();
        assert!(text.contains("after-bad"), "{text}");
        // 租户头不匹配不投递
        publish(java_ws_payload("tenant-2"), Some("2")).await;
        assert!(next_ws(&mut on_b, 500).await.is_none());

        // Broker 断开全部连接后，订阅与发布都自动恢复
        if let Ok(container) = std::env::var("YUDAO_TEST_RABBITMQ_CONTAINER") {
            let status = std::process::Command::new("docker")
                .args([
                    "exec",
                    &container,
                    "rabbitmqctl",
                    "close_all_connections",
                    "yudao-it",
                ])
                .output()
                .unwrap();
            assert!(status.status.success(), "{status:?}");
            let mut recovered = false;
            for _ in 0..30 {
                tokio::time::sleep(Duration::from_millis(500)).await;
                if a.send(2, Some(1), 1, "mq-test", r#"{"after":"reconnect"}"#.into())
                    .await
                    .is_ok()
                    && let Some(text) = next_ws(&mut on_b, 1_000).await
                {
                    assert!(text.contains("reconnect"), "{text}");
                    recovered = true;
                    break;
                }
            }
            assert!(recovered, "断开后未恢复");
        }
    }

    #[cfg(feature = "mq-kafka")]
    #[tokio::test(flavor = "multi_thread")]
    #[ignore = "需要 YUDAO_TEST_KAFKA_BOOTSTRAP_SERVERS 指向本地 Kafka"]
    async fn kafka_sender_spans_instances() {
        use rskafka::client::partition::{Compression, UnknownTopicHandling};

        let servers = std::env::var("YUDAO_TEST_KAFKA_BOOTSTRAP_SERVERS").unwrap();
        let brokers = SenderBrokers {
            kafka_bootstrap_servers: Some(servers.clone()),
            ..SenderBrokers::default()
        };
        let unique = &uuid::Uuid::new_v4().simple().to_string()[..8];
        let Cluster {
            names, mut on_b, ..
        } = mq_cluster_round_trip(SenderType::Kafka, &brokers, unique, false).await;

        // 按 Spring Kafka `JsonSerializer` 的头发布 Java 报文
        let client = rskafka::client::ClientBuilder::new(vec![servers])
            .build()
            .await
            .unwrap();
        let partition = client
            .partition_client(names.topic.as_str(), 0, UnknownTopicHandling::Retry)
            .await
            .unwrap();
        let record = |payload: String, tenant: &str| rskafka::record::Record {
            key: None,
            value: Some(payload.into_bytes()),
            headers: [
                (
                    "__TypeId__".to_owned(),
                    Kind::WebSocket.kafka_type_id().as_bytes().to_vec(),
                ),
                ("tenant-id".to_owned(), tenant.as_bytes().to_vec()),
            ]
            .into(),
            timestamp: chrono::Utc::now(),
        };
        partition
            .produce(
                vec![
                    record(java_ws_payload("header"), "1"),
                    record("not json".into(), "1"),
                    record(java_ws_payload("tenant-2"), "2"),
                    record(java_ws_payload("after-bad"), "1"),
                ],
                Compression::NoCompression,
            )
            .await
            .unwrap();
        let text = next_ws(&mut on_b, 10_000).await.unwrap();
        assert!(text.contains("header"), "{text}");
        let text = next_ws(&mut on_b, 10_000).await.unwrap();
        assert!(text.contains("after-bad"), "{text}");
        assert!(next_ws(&mut on_b, 500).await.is_none());
    }

    #[cfg(feature = "mq-rocketmq")]
    #[tokio::test(flavor = "multi_thread")]
    #[ignore = "需要 YUDAO_TEST_ROCKETMQ_NAME_SERVER 指向本地 RocketMQ"]
    async fn rocketmq_sender_spans_instances() {
        use rocketmq_client_rust::{
            ClientRuntime, ClientRuntimeConfig, DefaultMQProducer, TelemetryHandle,
        };
        use rocketmq_model::common::message::message_single::Message;

        let name_server = std::env::var("YUDAO_TEST_ROCKETMQ_NAME_SERVER").unwrap();
        let unique = &uuid::Uuid::new_v4().simple().to_string()[..8];
        // 消费者只在启动和定时刷新路由时发现主题，先在 Broker 上建好
        if let Ok(container) = std::env::var("YUDAO_TEST_ROCKETMQ_BROKER_CONTAINER") {
            let inner = std::env::var("YUDAO_TEST_ROCKETMQ_INNER_NAME_SERVER").unwrap();
            for suffix in ["websocket", "sse"] {
                let topic = mq_test_names(unique, suffix).topic;
                let status = std::process::Command::new("docker")
                    .args([
                        "exec",
                        &container,
                        "sh",
                        "mqadmin",
                        "updateTopic",
                        "-n",
                        &inner,
                    ])
                    .args(["-c", "DefaultCluster", "-t", &topic])
                    .output()
                    .unwrap();
                assert!(status.status.success(), "{status:?}");
            }
        }
        let brokers = SenderBrokers {
            rocketmq_name_server: Some(name_server.clone()),
            ..SenderBrokers::default()
        };
        let Cluster {
            names, mut on_b, ..
        } = mq_cluster_round_trip(SenderType::RocketMq, &brokers, unique, true).await;

        // 按 Java `TenantRocketMQSendMessageHook` 的用户属性发布 Java 报文
        let context = rocketmq_runtime::RuntimeContext::try_from_current("yudao-it").unwrap();
        let runtime = ClientRuntime::try_new(
            context.service_context("rocketmq-client"),
            ClientRuntimeConfig::default(),
            TelemetryHandle::noop(),
        )
        .unwrap();
        let mut producer = DefaultMQProducer::builder(runtime)
            .producer_group(format!("yudao-it-{unique}-java"))
            .name_server_addr(name_server)
            .build();
        producer.start().await.unwrap();
        for (payload, tenant) in [
            (java_ws_payload("header"), "1"),
            ("not json".to_owned(), "1"),
            (java_ws_payload("tenant-2"), "2"),
            (java_ws_payload("after-bad"), "1"),
        ] {
            let message = Message::builder()
                .topic(names.topic.as_str())
                .body(payload.into_bytes())
                .raw_property("tenant-id", tenant)
                .unwrap()
                .build()
                .unwrap();
            producer.send_with_timeout(message, 3_000).await.unwrap();
        }
        // 并发消费不保证顺序：收齐两条租户 1 的消息，且租户 2 的不到达
        let mut texts = Vec::new();
        while let Some(text) = next_ws(&mut on_b, 10_000).await {
            texts.push(text);
            if texts.len() == 2 {
                break;
            }
        }
        texts.sort();
        assert_eq!(texts.len(), 2, "{texts:?}");
        assert!(texts[0].contains("after-bad"), "{texts:?}");
        assert!(texts[1].contains("header"), "{texts:?}");
        assert!(next_ws(&mut on_b, 1_000).await.is_none());
        producer.shutdown().await;
    }
}
