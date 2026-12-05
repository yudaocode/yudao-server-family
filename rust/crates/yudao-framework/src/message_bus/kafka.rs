//! Kafka 发送器（特性 `mq-kafka`），对应 Java `KafkaWebSocketMessageSender`/`KafkaSseMessageSender`：
//! - 发布到 `topic`，键为空、消息体为平铺 JSON，头 `__TypeId__` 为 Java 消息类（Spring Kafka
//!   `JsonSerializer`），带租户时加 `tenant-id`；分区按轮询选择。发布失败只记日志、不报错（Java 同样
//!   捕获 `ExecutionException` 后记日志）。
//! - 订阅：Java 每个实例用「消费组-随机 UUID」各成一组实现广播；Rust 不加入消费组，直接从每个分区的
//!   最新位置读，同样每个实例收到全部新消息。差异：Java 新组按 `auto-offset-reset: earliest` 会在启动时
//!   重放主题里保留的旧消息，Rust 只处理启动之后的消息；分区只在启动时发现。
//! - 主题不存在时以 1 个分区、1 个副本创建（Java 依赖 Broker 自动建主题）；生产环境建议预先建好。
//! - 只支持明文连接（未启用 rskafka 的 TLS、SASL 与压缩）。

use std::collections::BTreeMap;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};

use futures_util::StreamExt;
use rskafka::client::consumer::{StartOffset, StreamConsumerBuilder};
use rskafka::client::partition::{Compression, PartitionClient, UnknownTopicHandling};
use rskafka::client::{Client, ClientBuilder};
use rskafka::record::Record;

use super::{
    BusMessage, Deliver, Envelope, HEADER_TENANT_ID, Kind, Publisher, RECONNECT_DELAY,
    SenderBrokers, SenderError, SenderNames, encode, receive,
};

const KAFKA: &str = "kafka";
/// Spring Boot `spring.kafka.bootstrap-servers` 的默认值。
const DEFAULT_BOOTSTRAP: &str = "localhost:9092";
/// 单次拉取的最长等待。
const MAX_WAIT_MS: i32 = 500;

pub(crate) struct KafkaPublisher {
    topic: String,
    partitions: Vec<PartitionClient>,
    next: AtomicUsize,
}

impl KafkaPublisher {
    pub(crate) async fn publish(&self, kind: Kind, message: &BusMessage) -> crate::Result<()> {
        let mut headers = BTreeMap::new();
        headers.insert(
            "__TypeId__".to_owned(),
            kind.kafka_type_id().as_bytes().to_vec(),
        );
        if let Some(tenant) = message.tenant_id {
            headers.insert(HEADER_TENANT_ID.to_owned(), tenant.to_string().into_bytes());
        }
        let record = Record {
            key: None,
            value: Some(encode(kind, Envelope::Plain, message).into_bytes()),
            headers,
            timestamp: chrono::Utc::now(),
        };
        let index = self.next.fetch_add(1, Ordering::Relaxed) % self.partitions.len();
        if let Err(error) = self.partitions[index]
            .produce(vec![record], Compression::NoCompression)
            .await
        {
            tracing::error!(
                kind = kind.label(),
                topic = self.topic,
                %error,
                event_id = message.event_id.as_deref().unwrap_or_default(),
                "[message_bus] 发送消息到 Kafka 失败"
            );
        }
        Ok(())
    }
}

fn header_tenant(record: &Record) -> Option<String> {
    record
        .headers
        .get(HEADER_TENANT_ID)
        .map(|value| String::from_utf8_lossy(value).into_owned())
}

/// 主题的分区编号；不存在时创建。
async fn partitions(client: &Client, topic: &str) -> rskafka::client::error::Result<Vec<i32>> {
    let find = |topics: Vec<rskafka::topic::Topic>| {
        topics
            .into_iter()
            .find(|candidate| candidate.name == topic)
            .map(|candidate| candidate.partitions.into_iter().collect::<Vec<_>>())
    };
    if let Some(found) = find(client.list_topics().await?).filter(|found| !found.is_empty()) {
        return Ok(found);
    }
    match client
        .controller_client()?
        .create_topic(topic, 1, 1, 5_000)
        .await
    {
        Ok(()) => tracing::info!(topic, "[message_bus] 已创建 Kafka 主题"),
        // 其它实例同时创建
        Err(error) => {
            tracing::warn!(topic, %error, "[message_bus] 创建 Kafka 主题未成功，按已存在处理")
        }
    }
    for _ in 0..20 {
        if let Some(found) = find(client.list_topics().await?).filter(|found| !found.is_empty()) {
            return Ok(found);
        }
        tokio::time::sleep(std::time::Duration::from_millis(250)).await;
    }
    Ok(vec![0])
}

pub(crate) async fn start(
    deliver: &Deliver,
    kind: Kind,
    names: &SenderNames,
    brokers: &SenderBrokers,
) -> Result<Publisher, SenderError> {
    if names.topic.is_empty() {
        return Err(SenderError::InvalidSetting {
            sender: KAFKA,
            setting: "topic",
        });
    }
    let bootstrap: Vec<String> = brokers
        .kafka_bootstrap_servers
        .as_deref()
        .filter(|servers| !servers.is_empty())
        .unwrap_or(DEFAULT_BOOTSTRAP)
        .split(',')
        .map(|server| server.trim().to_owned())
        .filter(|server| !server.is_empty())
        .collect();
    let client = ClientBuilder::new(bootstrap)
        .client_id(format!("{}-{}", names.consumer_group, uuid::Uuid::new_v4()))
        .build()
        .await
        .map_err(|error| SenderError::connect(KAFKA, error))?;
    let partition_ids = partitions(&client, &names.topic)
        .await
        .map_err(|error| SenderError::connect(KAFKA, error))?;
    let mut producers = Vec::with_capacity(partition_ids.len());
    for partition in &partition_ids {
        let producer = client
            .partition_client(
                names.topic.as_str(),
                *partition,
                UnknownTopicHandling::Retry,
            )
            .await
            .map_err(|error| SenderError::connect(KAFKA, error))?;
        // 订阅从启动时的最新位置开始，先取位置再返回，保证返回后发布的消息都能收到
        let consumer = Arc::new(
            client
                .partition_client(
                    names.topic.as_str(),
                    *partition,
                    UnknownTopicHandling::Retry,
                )
                .await
                .map_err(|error| SenderError::connect(KAFKA, error))?,
        );
        let start = consumer
            .get_offset(rskafka::client::partition::OffsetAt::Latest)
            .await
            .map_err(|error| SenderError::connect(KAFKA, error))?;
        tokio::spawn(run_partition(deliver.clone(), kind, consumer, start));
        producers.push(producer);
    }
    tracing::info!(
        kind = kind.label(),
        topic = names.topic,
        partitions = partition_ids.len(),
        "[message_bus] Kafka 发送器已订阅"
    );
    Ok(Publisher::Kafka(Box::new(KafkaPublisher {
        topic: names.topic.clone(),
        partitions: producers,
        next: AtomicUsize::new(0),
    })))
}

/// 读一个分区。出错后从下一条继续（位置失效时从最新位置），间隔 [`RECONNECT_DELAY`]。
async fn run_partition(deliver: Deliver, kind: Kind, client: Arc<PartitionClient>, start: i64) {
    let mut offset = StartOffset::At(start);
    loop {
        let mut stream = StreamConsumerBuilder::new(Arc::clone(&client), offset)
            .with_max_wait_ms(MAX_WAIT_MS)
            .build();
        while let Some(item) = stream.next().await {
            match item {
                Ok((record, _high_watermark)) => {
                    offset = StartOffset::At(record.offset + 1);
                    let tenant = header_tenant(&record.record);
                    if let Some(value) = &record.record.value {
                        receive(
                            &deliver,
                            kind,
                            Envelope::Plain,
                            KAFKA,
                            value,
                            tenant.as_deref(),
                        );
                    }
                }
                Err(error) => {
                    tracing::warn!(
                        kind = kind.label(),
                        partition = client.partition(),
                        %error,
                        "[message_bus] Kafka 拉取出错，准备重试"
                    );
                    if matches!(
                        error,
                        rskafka::client::error::Error::ServerError {
                            protocol_error: rskafka::client::error::ProtocolError::OffsetOutOfRange,
                            ..
                        }
                    ) {
                        offset = StartOffset::Latest;
                    }
                    break;
                }
            }
        }
        tokio::time::sleep(RECONNECT_DELAY).await;
    }
}
