//! 授权 state 的缓存，对应 JustAuth `AuthStateCache` 的 Redis 版：键 `social_auth_state:{state}`，值为
//! 生成授权地址时的上下文（`binding`），比较一致后才原子删除。

use ::redis::AsyncCommands;
use yudao_framework::redis::RedisConnection;

/// 授权 state 的缓存键前缀与有效期（yaml `justauth.cache.prefix`、`timeout: 24h`）。
const STATE_KEY_PREFIX: &str = "social_auth_state:";
const STATE_TIMEOUT_SECS: u64 = 24 * 60 * 60;

/// 写入 state，值为 `binding`，24 小时过期。
pub(super) async fn save(
    redis: &RedisConnection,
    state: &str,
    binding: &str,
) -> yudao_framework::Result<()> {
    let mut redis = redis.clone();
    let _: () = redis
        .set_ex(
            format!("{STATE_KEY_PREFIX}{state}"),
            binding,
            STATE_TIMEOUT_SECS,
        )
        .await?;
    Ok(())
}

/// 原子比较并删除：值等于 `binding` 时删除并返回 `true`；不存在或不等时不删除。并发的同一 state 只有一个
/// 请求取到；另一租户、用户类型、平台或客户端的请求不通过，也不消耗该 state。
pub(super) async fn take(
    redis: &RedisConnection,
    state: &str,
    binding: &str,
) -> yudao_framework::Result<bool> {
    let mut redis = redis.clone();
    let deleted: i64 = ::redis::Script::new(
        "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end",
    )
    .key(format!("{STATE_KEY_PREFIX}{state}"))
    .arg(binding)
    .invoke_async(&mut redis)
    .await?;
    Ok(deleted == 1)
}
