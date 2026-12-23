//! 自动重连的 Redis 连接，以及验证码存储的 Redis 实现。

use std::time::Duration;

use ::redis::AsyncCommands;
pub use ::redis::aio::ConnectionManager as RedisConnection;
use ::redis::aio::ConnectionManagerConfig;

use crate::captcha::CaptchaStore;
use crate::common::exception::Result;
use crate::security::BoxFuture;

/// 等待响应的时间，同 Redisson `timeout` 的默认值（Java 没有另外配置）。客户端库默认只等 500 毫秒。
const RESPONSE_TIMEOUT: Duration = Duration::from_secs(3);

/// 建立自动重连的连接。
pub async fn connect(url: &str) -> std::result::Result<RedisConnection, ::redis::RedisError> {
    let client = ::redis::Client::open(url)?;
    let config = ConnectionManagerConfig::new().set_response_timeout(Some(RESPONSE_TIMEOUT));
    RedisConnection::new_with_config(client, config).await
}

/// 验证码存储的 Redis 实现（AJ `RedisCaptchaServiceImpl`：纯字符串值、无前缀）。
impl CaptchaStore for RedisConnection {
    fn set<'a>(&'a self, key: &'a str, value: &'a str, seconds: u64) -> BoxFuture<'a, Result<()>> {
        Box::pin(async move {
            let mut redis = self.clone();
            let _: () = redis.set_ex(key, value, seconds).await?;
            Ok(())
        })
    }

    fn take<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<Option<String>>> {
        Box::pin(async move {
            let mut redis = self.clone();
            let value: Option<String> = redis.get_del(key).await?;
            Ok(value)
        })
    }

    fn delete<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<bool>> {
        Box::pin(async move {
            let mut redis = self.clone();
            let removed: i64 = redis.del(key).await?;
            Ok(removed > 0)
        })
    }
}

#[cfg(test)]
mod tests {
    use std::io::{Read, Write};

    use super::*;

    /// 响应慢于客户端库默认的 500 毫秒时，照常取到结果。
    #[tokio::test]
    async fn waits_for_slow_response() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("redis://{}", listener.local_addr().unwrap());
        std::thread::spawn(move || {
            let (mut socket, _) = listener.accept().unwrap();
            let mut buffer = [0; 4096];
            while let Ok(size @ 1..) = socket.read(&mut buffer) {
                let request = String::from_utf8_lossy(&buffer[..size]);
                let reply = if request.contains("PING") {
                    std::thread::sleep(Duration::from_millis(1_200));
                    "+PONG\r\n".to_owned()
                } else {
                    // 建立连接时上报的客户端名称与版本
                    "+OK\r\n".repeat(request.matches("SETINFO").count())
                };
                socket.write_all(reply.as_bytes()).unwrap();
            }
        });
        let mut connection = connect(&url).await.unwrap();
        let reply: String = ::redis::cmd("PING")
            .query_async(&mut connection)
            .await
            .unwrap();
        assert_eq!(reply, "PONG");
    }
}
