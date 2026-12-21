//! 幂等的 Redis 访问，对应 Java `IdempotentRedisDAO`：`SET idempotent:{key} "" NX PX {毫秒}`、`DEL`。

use ::redis::AsyncCommands;

use crate::common::exception::Result;
use crate::protection::time_unit::TimeUnit;
use crate::redis::RedisConnection;

/// Java `IdempotentRedisDAO.IDEMPOTENT`，`%s` 为 Key 解析器的结果。
const IDEMPOTENT: &str = "idempotent:";

fn format_key(key: &str) -> String {
    format!("{IDEMPOTENT}{key}")
}

/// 对应 `setIfAbsent(key, timeout, timeUnit)`：键不存在时写入空串并设置有效期，返回是否写入。有效期按毫秒
/// 下发（Spring 对秒及以上单位用 `EX`，效果相同）；有效期为 0 时 Redis 报错，与 Java 一样按系统异常处理。
pub(in crate::protection) async fn set_if_absent(
    redis: &mut RedisConnection,
    key: &str,
    timeout: u32,
    unit: TimeUnit,
) -> Result<bool> {
    let millis = unit.to_millis(u64::from(timeout));
    let written: Option<String> = ::redis::cmd("SET")
        .arg(format_key(key))
        .arg("")
        .arg("NX")
        .arg("PX")
        .arg(millis)
        .query_async(redis)
        .await?;
    Ok(written.is_some())
}

/// 对应 `delete(key)`。
pub(in crate::protection) async fn delete(redis: &mut RedisConnection, key: &str) -> Result<()> {
    let _removed: i64 = redis.del(format_key(key)).await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use super::*;

    async fn connect() -> RedisConnection {
        let url = std::env::var("YUDAO_TEST_REDIS_URL").unwrap();
        crate::redis::connect(&url).await.unwrap()
    }

    #[test]
    fn key_format_matches_java() {
        assert_eq!(format_key("abc"), "idempotent:abc");
    }

    #[tokio::test]
    #[ignore = "需要 YUDAO_TEST_REDIS_URL 指向专用 Redis"]
    async fn set_if_absent_locks_until_deleted_or_expired() {
        let mut redis = connect().await;
        let key = uuid::Uuid::new_v4().simple().to_string();
        let redis_key = format_key(&key);

        assert!(
            set_if_absent(&mut redis, &key, 2, TimeUnit::Seconds)
                .await
                .unwrap()
        );
        assert!(
            !set_if_absent(&mut redis, &key, 2, TimeUnit::Seconds)
                .await
                .unwrap()
        );
        // 值是空串，带有效期
        let value: String = redis.get(&redis_key).await.unwrap();
        assert_eq!(value, "");
        let ttl: i64 = redis.pttl(&redis_key).await.unwrap();
        assert!((1..=2000).contains(&ttl), "{ttl}");

        // 删除后可再次写入
        delete(&mut redis, &key).await.unwrap();
        assert!(
            set_if_absent(&mut redis, &key, 300, TimeUnit::Milliseconds)
                .await
                .unwrap()
        );
        // 到期后可再次写入
        tokio::time::sleep(Duration::from_millis(500)).await;
        assert!(
            set_if_absent(&mut redis, &key, 1, TimeUnit::Minutes)
                .await
                .unwrap()
        );
        let ttl: i64 = redis.pttl(&redis_key).await.unwrap();
        assert!((1..=60_000).contains(&ttl) && ttl > 2_000, "{ttl}");
        delete(&mut redis, &key).await.unwrap();
    }

    /// 有效期为 0：Redis 拒绝，作为系统异常返回（与 Java 抛出 Redis 异常一致）。
    #[tokio::test]
    #[ignore = "需要 YUDAO_TEST_REDIS_URL 指向专用 Redis"]
    async fn zero_timeout_is_a_system_error() {
        let mut redis = connect().await;
        let key = uuid::Uuid::new_v4().simple().to_string();
        let error = set_if_absent(&mut redis, &key, 0, TimeUnit::Seconds)
            .await
            .unwrap_err();
        assert_eq!(error.code(), 500);
    }
}
