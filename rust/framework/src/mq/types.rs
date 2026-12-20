//! 传输层共用的类型：租户头名称、收到报文的回调、发布的报文、连接错误与重连间隔。

/// 租户头，对应 Java `TenantRedisMessageInterceptor`、`TenantKafkaProducerInterceptor`、
/// `TenantRabbitMQInitializer`、`TenantRocketMQSendMessageHook` 写入的 `tenant-id`。
pub(crate) const HEADER_TENANT_ID: &str = "tenant-id";

/// 收到一条报文：消息体与传输层的 `tenant-id` 头（Redis 没有传输头，总是 `None`）。
#[cfg(any(
    feature = "ws-redis",
    feature = "mq-kafka",
    feature = "mq-rabbitmq",
    feature = "mq-rocketmq"
))]
pub(crate) type Receive = std::sync::Arc<dyn Fn(&[u8], Option<&str>) + Send + Sync>;

/// 发布到 Kafka、RabbitMQ、RocketMQ 的一条报文。
#[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq", feature = "mq-rocketmq"))]
pub(crate) struct Outgoing {
    pub(crate) payload: String,
    /// Spring 的 `__TypeId__`（Kafka `JsonSerializer`、AMQP `Jackson2JsonMessageConverter`），RocketMQ 不用。
    #[cfg_attr(
        not(any(feature = "mq-kafka", feature = "mq-rabbitmq")),
        allow(dead_code)
    )]
    pub(crate) type_id: &'static str,
    /// 有值时写入 [`HEADER_TENANT_ID`]。
    pub(crate) tenant_id: Option<i64>,
    /// 只用于失败日志的定位。
    #[cfg_attr(not(feature = "mq-kafka"), allow(dead_code))]
    pub(crate) event_id: Option<String>,
}

/// 连接或配置失败。不带连接串，避免把密码写进日志。
#[cfg(any(
    feature = "ws-redis",
    feature = "mq-kafka",
    feature = "mq-rabbitmq",
    feature = "mq-rocketmq"
))]
#[derive(Debug)]
pub(crate) enum MqError {
    /// 必填的名称或地址为空。
    InvalidSetting {
        broker: &'static str,
        setting: &'static str,
    },
    Connect {
        broker: &'static str,
        reason: String,
    },
}

#[cfg(any(
    feature = "ws-redis",
    feature = "mq-kafka",
    feature = "mq-rabbitmq",
    feature = "mq-rocketmq"
))]
impl MqError {
    pub(crate) fn connect(broker: &'static str, error: impl std::fmt::Display) -> Self {
        Self::Connect {
            broker,
            reason: error.to_string(),
        }
    }
}

/// 订阅断开后的重连间隔（RocketMQ 客户端自己重连，不用它）。
#[cfg(any(feature = "ws-redis", feature = "mq-kafka", feature = "mq-rabbitmq"))]
pub(crate) const RECONNECT_DELAY: std::time::Duration = std::time::Duration::from_secs(1);
