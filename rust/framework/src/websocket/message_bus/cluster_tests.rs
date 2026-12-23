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

fn docker(args: &[&str]) {
    let output = std::process::Command::new("docker")
        .args(args)
        .output()
        .unwrap();
    assert!(output.status.success(), "docker {args:?}: {output:?}");
}

/// 发送一条消息，必须在 7 秒内有结果（成功或失败），返回耗时。
async fn send_promptly(a: &WebSocketMessageSender) -> Duration {
    let started = std::time::Instant::now();
    let _ = tokio::time::timeout(
        Duration::from_secs(7),
        a.send(2, Some(1), 1, "mq-test", r#"{"during":"outage"}"#.into()),
    )
    .await
    .expect("Broker 不可用时发布没有按时返回");
    started.elapsed()
}

/// 反复发送带 `mark` 的消息，直到实例 B 在 60 秒内收到；故障期间的迟到消息忽略。
async fn assert_recovers(a: &WebSocketMessageSender, on_b: &mut mpsc::Receiver<WsOut>, mark: &str) {
    let deadline = tokio::time::Instant::now() + Duration::from_secs(60);
    while tokio::time::Instant::now() < deadline {
        let _ = a
            .send(2, Some(1), 1, "mq-test", format!(r#"{{"after":"{mark}"}}"#))
            .await;
        while let Some(text) = next_ws(on_b, 1_000).await {
            if text.contains(mark) {
                return;
            }
        }
    }
    panic!("{mark} 之后发布或订阅未恢复");
}

/// Broker 无响应（暂停）与停机重启期间发布按时返回，恢复后发布和订阅自动继续。停机时长超过客户端的
/// 前几次重试，容器须映射固定端口（随机映射的端口重启后会变）。
async fn assert_survives_outages(
    container: &str,
    a: &WebSocketMessageSender,
    on_b: &mut mpsc::Receiver<WsOut>,
) {
    for (down, up) in [("pause", "unpause"), ("stop", "start")] {
        docker(&[down, container]);
        send_promptly(a).await;
        tokio::time::sleep(Duration::from_secs(20)).await;
        send_promptly(a).await;
        docker(&[up, container]);
        assert_recovers(a, on_b, up).await;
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
        let rabbitmqctl = |args: &[&str]| {
            docker(&[&["exec", container.as_str(), "rabbitmqctl"], args].concat());
        };
        rabbitmqctl(&["close_all_connections", "yudao-it"]);
        assert_recovers(&a, &mut on_b, "reconnect").await;

        // 内存告警时 Broker 不再处理发布：首次等到超时，之后已知流控、立即失败；解除后原连接继续可用
        rabbitmqctl(&["set_vm_memory_high_watermark", "0"]);
        send_promptly(&a).await;
        assert!(send_promptly(&a).await < Duration::from_secs(1));
        rabbitmqctl(&["set_vm_memory_high_watermark", "0.6"]);
        assert_recovers(&a, &mut on_b, "unblocked").await;

        assert_survives_outages(&container, &a, &mut on_b).await;
    }
}

/// 发布以 Broker 的确认为准：队列拒收、Broker 无响应都返回错误，恢复后继续可用。
#[cfg(feature = "mq-rabbitmq")]
#[tokio::test(flavor = "multi_thread")]
#[ignore = "需要 YUDAO_TEST_RABBITMQ_URL 指向本地 RabbitMQ"]
async fn rabbitmq_publish_requires_confirm() {
    use lapin::options::{QueueBindOptions, QueueDeclareOptions, QueueDeleteOptions};
    use lapin::types::{AMQPValue, FieldTable, LongString, ShortString};

    let url = std::env::var("YUDAO_TEST_RABBITMQ_URL").unwrap();
    let unique = &uuid::Uuid::new_v4().simple().to_string()[..8];
    let names = mq_test_names(unique, "confirm");
    let (received, mut inbox) = mpsc::unbounded_channel();
    let receive: crate::mq::Receive =
        std::sync::Arc::new(move |payload: &[u8], _: Option<&str>| {
            let _ = received.send(String::from_utf8_lossy(payload).into_owned());
        });
    let publisher =
        crate::mq::rabbitmq::connect(Some(&url), &names.exchange, &names.queue, "it", receive)
            .await
            .unwrap();
    let publish = async |payload: &str| {
        let message = crate::mq::Outgoing {
            payload: payload.to_owned(),
            type_id: Kind::WebSocket.rabbitmq_type_id(),
            tenant_id: None,
            event_id: None,
        };
        let started = std::time::Instant::now();
        (publisher.publish(&message).await, started.elapsed())
    };
    publish("first").await.0.unwrap();
    let first = tokio::time::timeout(Duration::from_secs(10), inbox.recv()).await;
    assert_eq!(first.unwrap().as_deref(), Some("first"));

    // 同一交换机上再绑一个只放得下一条、满了就拒收的队列：第二条被 Broker 以 nack 拒绝
    let connection = lapin::Connection::connect(&url, lapin::ConnectionProperties::default())
        .await
        .unwrap();
    let channel = connection.create_channel().await.unwrap();
    let full = format!("{}-full", names.queue);
    let mut limits = FieldTable::default();
    limits.insert(ShortString::from("x-max-length"), AMQPValue::LongInt(1));
    limits.insert(
        ShortString::from("x-overflow"),
        AMQPValue::LongString(LongString::from("reject-publish")),
    );
    channel
        .queue_declare(
            ShortString::from(full.as_str()),
            QueueDeclareOptions {
                exclusive: true,
                ..QueueDeclareOptions::default()
            },
            limits,
        )
        .await
        .unwrap();
    channel
        .queue_bind(
            ShortString::from(full.as_str()),
            ShortString::from(names.exchange.as_str()),
            ShortString::from(""),
            QueueBindOptions::default(),
            FieldTable::default(),
        )
        .await
        .unwrap();
    publish("fills").await.0.unwrap();
    let error = publish("rejected")
        .await
        .0
        .expect_err("Broker 拒收却返回成功");
    assert!(error.to_string().contains("未确认"), "{error}");
    channel
        .queue_delete(
            ShortString::from(full.as_str()),
            QueueDeleteOptions::default(),
        )
        .await
        .unwrap();
    publish("accepted").await.0.unwrap();
    drop((channel, connection));

    let Ok(container) = std::env::var("YUDAO_TEST_RABBITMQ_CONTAINER") else {
        return;
    };
    // Broker 暂停：第一次在原连接上等不到确认，第二次重连没有回音，都在 5 秒的期限返回错误
    docker(&["pause", &container]);
    let outcomes = [publish("paused").await, publish("paused").await];
    docker(&["unpause", &container]);
    for (result, elapsed) in outcomes {
        assert!(result.is_err(), "Broker 无响应却返回成功");
        assert!(
            (Duration::from_secs(4)..Duration::from_secs(7)).contains(&elapsed),
            "{elapsed:?}"
        );
    }
    let deadline = tokio::time::Instant::now() + Duration::from_secs(60);
    let mut recovered = false;
    while !recovered && tokio::time::Instant::now() < deadline {
        let _ = publish("recovered").await;
        while let Ok(Some(text)) = tokio::time::timeout(Duration::from_secs(1), inbox.recv()).await
        {
            recovered |= text == "recovered";
        }
    }
    assert!(recovered, "恢复后发布或订阅没有继续");
}

/// 端口能连上但协议没有回音时，启动在 10 秒的期限返回错误。
#[cfg(feature = "mq-rabbitmq")]
#[tokio::test]
#[ignore = "需等待 10 秒的启动超时"]
async fn rabbitmq_start_fails_when_broker_is_silent() {
    let silent = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let address = silent.local_addr().unwrap();
    let brokers = SenderBrokers {
        rabbitmq_url: Some(format!("amqp://{address}/%2f")),
        ..SenderBrokers::default()
    };
    assert_start_fails(SenderType::RabbitMq, &brokers, 15).await;
}

/// 启动必须在 `seconds` 秒内返回错误。
#[cfg(any(feature = "mq-kafka", feature = "mq-rabbitmq"))]
async fn assert_start_fails(sender: SenderType, brokers: &SenderBrokers, seconds: u64) {
    let config = WebSocketConfig {
        sender,
        names: mq_test_names("down", "websocket"),
        ..WebSocketConfig::default()
    };
    let sender = WebSocketMessageSender::new(config, Vec::new());
    let started = tokio::time::timeout(Duration::from_secs(seconds), sender.start(brokers)).await;
    assert!(started.expect("启动一直等待").is_err());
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
        a, names, mut on_b, ..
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

    if let Ok(container) = std::env::var("YUDAO_TEST_KAFKA_CONTAINER") {
        assert_survives_outages(&container, &a, &mut on_b).await;
    }
}

/// Broker 连不上或没有回音时启动返回错误，不无限等待。
#[cfg(feature = "mq-kafka")]
#[tokio::test]
#[ignore = "需等待 30 秒的启动超时"]
async fn kafka_start_fails_when_broker_is_down() {
    let port = std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port();
    // 端口能连上但协议没有回音
    let silent = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let silent_port = silent.local_addr().unwrap().port();
    for port in [port, silent_port] {
        let brokers = SenderBrokers {
            kafka_bootstrap_servers: Some(format!("127.0.0.1:{port}")),
            ..SenderBrokers::default()
        };
        assert_start_fails(SenderType::Kafka, &brokers, 40).await;
    }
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
        a, names, mut on_b, ..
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

    if let Ok(container) = std::env::var("YUDAO_TEST_ROCKETMQ_BROKER_CONTAINER") {
        // Broker 默认关闭空闲 120 秒的连接：空闲之后首条消息就要送达
        tokio::time::sleep(Duration::from_secs(130)).await;
        a.send(2, Some(1), 1, "mq-test", r#"{"after":"idle"}"#.into())
            .await
            .unwrap();
        let text = next_ws(&mut on_b, 10_000).await.unwrap();
        assert!(text.contains("idle"), "{text}");
        assert_survives_outages(&container, &a, &mut on_b).await;
    }
    producer.shutdown().await;
}
