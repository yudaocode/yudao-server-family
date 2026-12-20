//! 自动重连的 Redis 连接，以及验证码存储的 Redis 实现。

use ::redis::AsyncCommands;
pub use ::redis::aio::ConnectionManager as RedisConnection;

use crate::captcha::CaptchaStore;
use crate::common::exception::Result;
use crate::security::BoxFuture;

/// 建立自动重连的连接。
pub async fn connect(url: &str) -> std::result::Result<RedisConnection, ::redis::RedisError> {
    let client = ::redis::Client::open(url)?;
    RedisConnection::new(client).await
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
