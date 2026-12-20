//! 推送总线的消息模型与报文，对应 Java `WebSocketPushMessage`、`SseMessage` 与各发送器的消息类
//! （`RedisWebSocketMessage`、`KafkaWebSocketMessage`、`RabbitMQWebSocketMessage`、`RocketMQWebSocketMessage`、
//! `RedisSseMessage`）。编解码不依赖传输，总是编译并由单元测试对照 Java 报文（`framework/tests/fixtures/message_bus/`）。

// 没有编入任何总线发送器时，编解码只有测试使用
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

use serde::{Deserialize, Deserializer, Serialize};

use crate::common::util::json::JsonLong;
use crate::mq::HEADER_TENANT_ID;

/// 推送的两类长连接。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Kind {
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
    pub(crate) fn redis_channel(self) -> &'static str {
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

/// 一条推送，对应 Java `WebSocketPushMessage` 与 `SseMessage`。
///
/// `tenant_id` 为空时 Java 视为系统级广播（不过滤租户）；Rust 发出的消息总带租户，只在收到
/// 其它实例（如 Java）的消息时出现空租户。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub(crate) struct BusMessage {
    /// WebSocket 的 `sessionId` 或 SSE 的 `connectionId`。
    pub(crate) target_id: Option<String>,
    pub(crate) user_type: Option<i32>,
    pub(crate) user_id: Option<i64>,
    pub(crate) message_type: Option<String>,
    pub(crate) message_content: Option<String>,
    pub(crate) event_id: Option<String>,
    pub(crate) tenant_id: Option<i64>,
    pub(crate) timestamp: Option<i64>,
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
            timestamp: Some(crate::common::util::time::to_epoch_millis(
                crate::common::util::time::now(),
            )),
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

#[cfg(test)]
mod tests {
    use super::*;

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

    /// `tests/fixtures/message_bus/` 下的报文与 Java 消息类经 Spring 风格 `ObjectMapper` 序列化的结果逐字段一致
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
                include_str!(concat!(
                    env!("CARGO_MANIFEST_DIR"),
                    "/tests/fixtures/message_bus/ws-redis.json"
                )),
            ),
            (
                Kind::WebSocket,
                Envelope::Plain,
                message(),
                include_str!(concat!(
                    env!("CARGO_MANIFEST_DIR"),
                    "/tests/fixtures/message_bus/ws-plain.json"
                )),
            ),
            (
                Kind::Sse,
                Envelope::Redis,
                message(),
                include_str!(concat!(
                    env!("CARGO_MANIFEST_DIR"),
                    "/tests/fixtures/message_bus/sse-redis.json"
                )),
            ),
            (
                Kind::Sse,
                Envelope::Plain,
                message(),
                include_str!(concat!(
                    env!("CARGO_MANIFEST_DIR"),
                    "/tests/fixtures/message_bus/sse-plain.json"
                )),
            ),
            (
                Kind::WebSocket,
                Envelope::Redis,
                big.clone(),
                include_str!(concat!(
                    env!("CARGO_MANIFEST_DIR"),
                    "/tests/fixtures/message_bus/ws-redis-big.json"
                )),
            ),
            (
                Kind::WebSocket,
                Envelope::Plain,
                big.clone(),
                include_str!(concat!(
                    env!("CARGO_MANIFEST_DIR"),
                    "/tests/fixtures/message_bus/ws-plain-big.json"
                )),
            ),
            (
                Kind::Sse,
                Envelope::Redis,
                big.clone(),
                include_str!(concat!(
                    env!("CARGO_MANIFEST_DIR"),
                    "/tests/fixtures/message_bus/sse-redis-big.json"
                )),
            ),
            (
                Kind::Sse,
                Envelope::Plain,
                big,
                include_str!(concat!(
                    env!("CARGO_MANIFEST_DIR"),
                    "/tests/fixtures/message_bus/sse-plain-big.json"
                )),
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
}
