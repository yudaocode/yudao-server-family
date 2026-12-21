//! 限流的 Redis 访问，对应 Java `RateLimiterRedisDAO`。
//!
//! Java 经 Redisson `RRateLimiter`（`RateType.OVERALL`）限流，状态写在 Redis 里。这里按 Redisson 4.8.0
//! （`yudao-dependencies` 锁定的版本）的 `RedissonRateLimiter` 移植 Lua 脚本与键布局，所以 Rust 与 Java
//! 实例对同一个限流键读写的是同一份数据，可以共用一个 Redis：
//!
//! | 键 | 类型 | 内容 |
//! | --- | --- | --- |
//! | `rate_limiter:{key}` | hash | `rate`、`interval`（毫秒）、`type`（0 = OVERALL）、`keepAliveTime`（0） |
//! | `{rate_limiter:{key}}:value` | string | 窗口内剩余的令牌数 |
//! | `{rate_limiter:{key}}:permits` | zset | 已发放的令牌，分值为毫秒时间戳，成员为 `struct.pack('Bc0I', ...)` |
//!
//! 取令牌的脚本（[`TRY_ACQUIRE`]）移植自 Redisson 的 `RedissonRateLimiter#tryAcquireAsync`，
//! 版权归 Nikita Koksharov 与 Redisson 项目所有，遵循 Apache License 2.0
//! （<https://www.apache.org/licenses/LICENSE-2.0>，源码 <https://github.com/redisson/redisson>）；
//! 仅把 Java 字符串拼接改写成带换行的 Lua 文本，逻辑没有改动。
//!
//! 与 Java DAO 的差异（Redis 里的最终状态相同）：
//! - Java 分四次往返：`getConfig`、`trySetRate`/`setRate`、`expire`、`tryAcquire`。Redisson 4.8.0 的
//!   `getConfig` 在键不存在时返回全 0 的配置而不是 `null`，所以 Java 的实际路径只有「配置相同则直接取」与
//!   「配置不同则 `setRate`（覆盖配置、删除 value 与 permits）再 `expire`」两条，`trySetRate` 分支取不到。
//!   这里把这两条合成一个脚本（[`ENSURE_RATE`]）原子执行，随后再取令牌，共两次往返；并发的两个请求不会
//!   再互相重置配置。
//! - Java 的 `rate`、`interval` 对比用 `Long.equals`；这里按 Redis 里的字符串对比，等价。

use std::sync::{LazyLock, OnceLock};

use ::redis::Script;

use crate::common::exception::Result;
use crate::protection::time_unit::TimeUnit;
use crate::redis::RedisConnection;

/// Java `RateLimiterRedisDAO.RATE_LIMITER`，`%s` 为 Key 解析器的结果。
const RATE_LIMITER: &str = "rate_limiter:";

/// 配置不同（或不存在）时改写配置并清空计数，对应 Java 的 `setRate(OVERALL, count, duration)` 加
/// `expire(duration)`；配置相同时什么都不做。`KEYS` 与 Redisson 的五个键同序，`ARGV[1]` 次数、
/// `ARGV[2]` 窗口毫秒。返回 1 表示改写过。
static ENSURE_RATE: LazyLock<Script> = LazyLock::new(|| {
    Script::new(
        "local config = redis.call('hmget', KEYS[1], 'rate', 'interval', 'type')\n\
         if config[1] == ARGV[1] and config[2] == ARGV[2] and config[3] == '0' then\n\
             return 0\n\
         end\n\
         redis.call('hset', KEYS[1], 'rate', ARGV[1])\n\
         redis.call('hset', KEYS[1], 'interval', ARGV[2])\n\
         redis.call('hset', KEYS[1], 'type', '0')\n\
         redis.call('hset', KEYS[1], 'keepAliveTime', '0')\n\
         redis.call('del', KEYS[2], KEYS[4])\n\
         for i = 1, 5 do\n\
             redis.call('pexpire', KEYS[i], ARGV[2])\n\
         end\n\
         return 1\n",
    )
});

/// 取一个令牌：没有可用令牌时返回需要等待的毫秒数，取到时返回 nil。移植自 Redisson 4.8.0
/// `RedissonRateLimiter#tryAcquireAsync(RedisCommand, Long)`（Apache-2.0，见模块文档）。
/// `KEYS` 为 `{name, value, client value, permits, client permits}`，`ARGV` 为
/// `{令牌数, 当前毫秒时间戳, 随机标识}`。
static TRY_ACQUIRE: LazyLock<Script> = LazyLock::new(|| {
    Script::new(
        "local rate = redis.call('hget', KEYS[1], 'rate');\n\
         local interval = redis.call('hget', KEYS[1], 'interval');\n\
         local type = redis.call('hget', KEYS[1], 'type');\n\
         assert(rate ~= false and interval ~= false and type ~= false, 'RateLimiter is not initialized')\n\
         \n\
         local valueName = KEYS[2];\n\
         local permitsName = KEYS[4];\n\
         if type == '1' then\n\
             valueName = KEYS[3];\n\
             permitsName = KEYS[5];\n\
         end;\n\
         \n\
         assert(tonumber(rate) >= tonumber(ARGV[1]), 'Requested permits amount cannot exceed defined rate');\n\
         \n\
         local currentValue = redis.call('get', valueName);\n\
         local res;\n\
         if currentValue ~= false then\n\
             local expiredValues = redis.call('zrangebyscore', permitsName, 0, tonumber(ARGV[2]) - interval);\n\
             local released = 0;\n\
             for i, v in ipairs(expiredValues) do\n\
                 local random, permits = struct.unpack('Bc0I', v);\n\
                 released = released + permits;\n\
             end;\n\
         \n\
             if released > 0 then\n\
                 redis.call('zremrangebyscore', permitsName, 0, tonumber(ARGV[2]) - interval);\n\
                 if tonumber(currentValue) + released > tonumber(rate) then\n\
                     local values = redis.call('zrange', permitsName, 0, -1);\n\
                     local used = 0;\n\
                     for i, v in ipairs(values) do\n\
                         local random, permits = struct.unpack('Bc0I', v);\n\
                         used = used + permits;\n\
                     end;\n\
                     currentValue = tonumber(rate) - used;\n\
                 else\n\
                     currentValue = tonumber(currentValue) + released;\n\
                 end;\n\
                 redis.call('set', valueName, currentValue);\n\
             end;\n\
         \n\
             if tonumber(currentValue) < tonumber(ARGV[1]) then\n\
                 local firstValue = redis.call('zrange', permitsName, 0, 0, 'withscores');\n\
                 res = 3 + interval - (tonumber(ARGV[2]) - tonumber(firstValue[2]));\n\
             else\n\
                 redis.call('zadd', permitsName, ARGV[2], struct.pack('Bc0I', string.len(ARGV[3]), ARGV[3], ARGV[1]));\n\
                 redis.call('decrby', valueName, ARGV[1]);\n\
                 res = nil;\n\
             end;\n\
         else\n\
             redis.call('set', valueName, rate);\n\
             redis.call('zadd', permitsName, ARGV[2], struct.pack('Bc0I', string.len(ARGV[3]), ARGV[3], ARGV[1]));\n\
             redis.call('decrby', valueName, ARGV[1]);\n\
             res = nil;\n\
         end;\n\
         \n\
         local keepAliveTime = redis.call('hget', KEYS[1], 'keepAliveTime');\n\
         if (keepAliveTime ~= false and tonumber(keepAliveTime) > 0) then\n\
             redis.call('pexpire', KEYS[1], keepAliveTime);\n\
             redis.call('pexpire', valueName, keepAliveTime);\n\
             redis.call('pexpire', permitsName, keepAliveTime);\n\
         else\n\
             local ttl = redis.call('pttl', KEYS[1]);\n\
             if ttl > 0 then\n\
                 redis.call('pexpire', valueName, ttl);\n\
                 redis.call('pexpire', permitsName, ttl);\n\
             end;\n\
         end;\n\
         return res;\n",
    )
});

/// Redisson `RedissonObject#suffixName`：名称里没有 `{` 时把整个名称包进哈希标签，保证五个键落在同一个
/// Redis Cluster 槽。
fn suffix_name(name: &str, suffix: &str) -> String {
    if name.contains('{') {
        format!("{name}:{suffix}")
    } else {
        format!("{{{name}}}:{suffix}")
    }
}

/// Redisson `ServiceManager#getId`：进程内固定的客户端标识，只用于 `PER_CLIENT` 类型的键名，
/// `OVERALL` 不读写这两个键，但脚本的 `KEYS` 需要占位。
fn client_id() -> &'static str {
    static ID: OnceLock<String> = OnceLock::new();
    ID.get_or_init(|| uuid::Uuid::new_v4().to_string())
}

/// 限流涉及的五个键，顺序同 Redisson 脚本的 `KEYS`。
pub(in crate::protection) fn redis_keys(key: &str) -> [String; 5] {
    let name = format!("{RATE_LIMITER}{key}");
    let value = suffix_name(&name, "value");
    let permits = suffix_name(&name, "permits");
    let client_value = suffix_name(&value, client_id());
    let client_permits = suffix_name(&permits, client_id());
    [name, value, client_value, permits, client_permits]
}

/// 对应 `RateLimiterRedisDAO#tryAcquire`：窗口为 `time` 个 `unit`（先按 `TimeUnit#toSeconds` 截断到秒，
/// 与 Java 一致），窗口内最多 `count` 次。
pub(in crate::protection) async fn try_acquire(
    redis: &mut RedisConnection,
    key: &str,
    count: u32,
    time: u32,
    unit: TimeUnit,
) -> Result<bool> {
    let interval_millis = TimeUnit::Seconds.to_millis(unit.to_seconds(u64::from(time)));
    let keys = redis_keys(key);

    let mut ensure = ENSURE_RATE.prepare_invoke();
    for key in &keys {
        ensure.key(key);
    }
    let _changed: i64 = ensure
        .arg(count)
        .arg(interval_millis)
        .invoke_async(redis)
        .await?;

    let mut acquire = TRY_ACQUIRE.prepare_invoke();
    for key in &keys {
        acquire.key(key);
    }
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |elapsed| {
            i64::try_from(elapsed.as_millis()).unwrap_or(i64::MAX)
        });
    let random = uuid::Uuid::new_v4().into_bytes().to_vec();
    // nil：取到；数字：需要再等待的毫秒数
    let wait: Option<i64> = acquire
        .arg(1)
        .arg(now)
        .arg(random)
        .invoke_async(redis)
        .await?;
    Ok(wait.is_none())
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use ::redis::AsyncCommands;

    use super::*;

    #[test]
    fn key_layout_matches_redisson() {
        let [name, value, client_value, permits, client_permits] = redis_keys("abc");
        assert_eq!(name, "rate_limiter:abc");
        assert_eq!(value, "{rate_limiter:abc}:value");
        assert_eq!(permits, "{rate_limiter:abc}:permits");
        assert_eq!(client_value, format!("{value}:{}", client_id()));
        assert_eq!(client_permits, format!("{permits}:{}", client_id()));
    }

    async fn connect() -> RedisConnection {
        let url = std::env::var("YUDAO_TEST_REDIS_URL").unwrap();
        crate::redis::connect(&url).await.unwrap()
    }

    async fn cleanup(redis: &mut RedisConnection, key: &str) {
        let keys = redis_keys(key);
        let _: i64 = redis.del(&keys[..]).await.unwrap();
    }

    /// Redisson 的键布局与 Lua 状态：窗口内最多 `count` 次，超过拒绝；配置一致时不重置；过窗口后恢复；
    /// 配置改变时重置；键带窗口时长的过期时间。
    #[tokio::test]
    #[ignore = "需要 YUDAO_TEST_REDIS_URL 指向专用 Redis"]
    async fn limits_within_window_like_redisson() {
        let mut redis = connect().await;
        let key = uuid::Uuid::new_v4().simple().to_string();
        let keys = redis_keys(&key);

        for attempt in 1..=3 {
            assert!(
                try_acquire(&mut redis, &key, 3, 2, TimeUnit::Seconds)
                    .await
                    .unwrap(),
                "第 {attempt} 次应放行"
            );
        }
        assert!(
            !try_acquire(&mut redis, &key, 3, 2, TimeUnit::Seconds)
                .await
                .unwrap()
        );

        // Redisson 的配置哈希与计数
        let config: std::collections::HashMap<String, String> =
            redis.hgetall(&keys[0]).await.unwrap();
        assert_eq!(config["rate"], "3");
        assert_eq!(config["interval"], "2000");
        assert_eq!(config["type"], "0");
        assert_eq!(config["keepAliveTime"], "0");
        let remaining: i64 = redis.get(&keys[1]).await.unwrap();
        assert_eq!(remaining, 0);
        let permits: i64 = redis.zcard(&keys[3]).await.unwrap();
        assert_eq!(permits, 3);
        let ttl: i64 = redis.pttl(&keys[0]).await.unwrap();
        assert!(
            (1..=2000).contains(&ttl),
            "配置键应带窗口时长的过期时间: {ttl}"
        );
        // 取令牌时 value、permits 的过期时间跟随配置键
        let value_ttl: i64 = redis.pttl(&keys[1]).await.unwrap();
        let permits_ttl: i64 = redis.pttl(&keys[3]).await.unwrap();
        assert!((1..=2000).contains(&value_ttl) && (1..=2000).contains(&permits_ttl));
        // OVERALL 不使用 client 键
        for client_key in [&keys[2], &keys[4]] {
            let exists: bool = redis.exists(client_key).await.unwrap();
            assert!(!exists);
        }

        // 配置变化（次数）：重置计数，立即可再取
        assert!(
            try_acquire(&mut redis, &key, 1, 2, TimeUnit::Seconds)
                .await
                .unwrap()
        );
        assert!(
            !try_acquire(&mut redis, &key, 1, 2, TimeUnit::Seconds)
                .await
                .unwrap()
        );
        cleanup(&mut redis, &key).await;
    }

    #[tokio::test]
    #[ignore = "需要 YUDAO_TEST_REDIS_URL 指向专用 Redis"]
    async fn recovers_after_window_and_truncates_to_seconds() {
        let mut redis = connect().await;
        let key = uuid::Uuid::new_v4().simple().to_string();
        assert!(
            try_acquire(&mut redis, &key, 1, 1, TimeUnit::Seconds)
                .await
                .unwrap()
        );
        assert!(
            !try_acquire(&mut redis, &key, 1, 1, TimeUnit::Seconds)
                .await
                .unwrap()
        );
        tokio::time::sleep(Duration::from_millis(1_300)).await;
        assert!(
            try_acquire(&mut redis, &key, 1, 1, TimeUnit::Seconds)
                .await
                .unwrap()
        );
        cleanup(&mut redis, &key).await;

        // 1 分钟换算成 60 秒
        let minute_key = uuid::Uuid::new_v4().simple().to_string();
        assert!(
            try_acquire(&mut redis, &minute_key, 5, 1, TimeUnit::Minutes)
                .await
                .unwrap()
        );
        let interval: String = redis
            .hget(&redis_keys(&minute_key)[0], "interval")
            .await
            .unwrap();
        assert_eq!(interval, "60000");
        cleanup(&mut redis, &minute_key).await;
    }

    /// 并发的 20 个请求只放行 `count` 个。
    #[tokio::test]
    #[ignore = "需要 YUDAO_TEST_REDIS_URL 指向专用 Redis"]
    async fn concurrent_requests_never_exceed_count() {
        let redis = connect().await;
        let key = uuid::Uuid::new_v4().simple().to_string();
        let mut tasks = Vec::new();
        for _ in 0..20 {
            let mut redis = redis.clone();
            let key = key.clone();
            tasks.push(tokio::spawn(async move {
                try_acquire(&mut redis, &key, 5, 30, TimeUnit::Seconds)
                    .await
                    .unwrap()
            }));
        }
        let mut allowed = 0;
        for task in tasks {
            if task.await.unwrap() {
                allowed += 1;
            }
        }
        assert_eq!(allowed, 5);
        cleanup(&mut redis.clone(), &key).await;
    }
}
