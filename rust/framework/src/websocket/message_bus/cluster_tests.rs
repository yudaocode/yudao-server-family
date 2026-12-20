//! Kafka、RabbitMQ、RocketMQ 发送器的两实例测试（`#[ignore]`，带对应特性并指向本地依赖运行）：实例 A
//! 发出的 WebSocket、SSE 消息到达实例 B，其它租户收不到；再按 Java 的头与属性注入 Java 报文。

use std::time::Duration;

use tokio::sync::mpsc;

#[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq"))]
use super::Kind;
use super::{SenderBrokers, SenderNames, SenderType};
use crate::sse::{SseConfig, SseMessageSender, SseOut};
use crate::websocket::connection::Connection;
use crate::websocket::sender::WsOut;
use crate::websocket::{WebSocketConfig, WebSocketMessageSender};

/// 等待下一条 WebSocket 文本帧。
async fn next_ws(rx: &mut mpsc::Receiver<WsOut>, millis: u64) -> Option<String> {
    match tokio::time::timeout(Duration::from_millis(millis), rx.recv()).await {
        Ok(Some(WsOut::Text(text))) => Some(text),
        _ => None,
    }
}

/// 测试用的 WebSocket、SSE 名称，带随机后缀，与其它运行互不干扰。
fn mq_test_names(unique: &str, suffix: &str) -> SenderNames {
    SenderNames::with_prefix(&format!("yudao-it-{unique}-{suffix}"))
}

/// 丢弃预热阶段的迟到消息，直到 500ms 内没有新消息。
#[cfg(feature = "mq-rocketmq")]
async fn drain<T>(rx: &mut mpsc::Receiver<T>) {
    while let Ok(Some(_)) = tokio::time::timeout(Duration::from_millis(500), rx.recv()).await {}
}

/// 两个实例（各一个 WebSocket、SSE 发送器）与实例 B 上的 WebSocket 连接队列。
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
