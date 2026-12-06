//! Redis Pub/Sub（特性 `ws-redis`），对应 Java `RedisMQTemplate#send`（`PUBLISH` 到消息类的频道）与
//! `AbstractRedisChannelMessageListener` 的订阅。租户在消息体的 `headers` 里，由报文编码负责。

use futures_util::StreamExt;

use super::{MqError, RECONNECT_DELAY, Receive};

/// 日志 target 沿用移动前的模块路径，已有的按模块过滤（如 `RUST_LOG`）不受目录调整影响。
const LOG_TARGET: &str = "yudao_framework::message_bus";

const REDIS: &str = "redis";

/// 一个频道的发布端。
pub(crate) struct RedisPublisher {
    connection: ::redis::aio::ConnectionManager,
    channel: &'static str,
}

impl RedisPublisher {
    /// `PUBLISH` 失败返回系统错误（Java 同样抛出）。
    pub(crate) async fn publish(&self, payload: String) -> crate::Result<()> {
        let mut connection = self.connection.clone();
        let _receivers: i64 = ::redis::cmd("PUBLISH")
            .arg(self.channel)
            .arg(payload)
            .query_async(&mut connection)
            .await?;
        Ok(())
    }
}

/// 连接并订阅 `channel`，收到的报文在后台交给 `receive`。订阅在返回前已生效。`scope` 只用于日志。
pub(crate) async fn connect(
    url: Option<&str>,
    channel: &'static str,
    scope: &'static str,
    receive: Receive,
) -> Result<RedisPublisher, MqError> {
    let url = url
        .filter(|url| !url.is_empty())
        .ok_or(MqError::InvalidSetting {
            broker: REDIS,
            setting: "redis_url",
        })?;
    let client = ::redis::Client::open(url).map_err(|error| MqError::connect(REDIS, error))?;
    let connection = ::redis::aio::ConnectionManager::new(client.clone())
        .await
        .map_err(|error| MqError::connect(REDIS, error))?;
    let pubsub = subscribe(&client, channel)
        .await
        .map_err(|error| MqError::connect(REDIS, error))?;
    tokio::spawn(run_subscriber(receive, client, channel, scope, pubsub));
    tracing::info!(target: LOG_TARGET, kind = scope, channel, "[message_bus] Redis 发送器已订阅");
    Ok(RedisPublisher {
        connection,
        channel,
    })
}

async fn subscribe(
    client: &::redis::Client,
    channel: &'static str,
) -> ::redis::RedisResult<::redis::aio::PubSub> {
    let mut pubsub = client.get_async_pubsub().await?;
    pubsub.subscribe(channel).await?;
    Ok(pubsub)
}

/// 订阅循环：连接断开后每隔 [`RECONNECT_DELAY`] 重新订阅（断开期间的消息丢失，与 Java 的
/// Redis Pub/Sub 相同）。
async fn run_subscriber(
    receive: Receive,
    client: ::redis::Client,
    channel: &'static str,
    scope: &'static str,
    first: ::redis::aio::PubSub,
) {
    let mut next = Some(first);
    loop {
        let pubsub = match next.take() {
            Some(pubsub) => pubsub,
            None => match subscribe(&client, channel).await {
                Ok(pubsub) => {
                    tracing::info!(
                        target: LOG_TARGET,
                        kind = scope,
                        "[message_bus] Redis 订阅已恢复"
                    );
                    pubsub
                }
                Err(error) => {
                    tracing::warn!(
                        target: LOG_TARGET,
                        kind = scope,
                        %error,
                        "[message_bus] Redis 重新订阅失败"
                    );
                    tokio::time::sleep(RECONNECT_DELAY).await;
                    continue;
                }
            },
        };
        let mut stream = pubsub.into_on_message();
        while let Some(message) = stream.next().await {
            (*receive)(message.get_payload_bytes(), None);
        }
        tracing::warn!(
            target: LOG_TARGET,
            kind = scope,
            "[message_bus] Redis 订阅连接断开，准备重连"
        );
        tokio::time::sleep(RECONNECT_DELAY).await;
    }
}
