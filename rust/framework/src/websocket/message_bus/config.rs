//! 发送器的类型、主题与地址配置，以及启动失败的错误。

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
    pub(super) fn not_compiled(self) -> SenderError {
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
