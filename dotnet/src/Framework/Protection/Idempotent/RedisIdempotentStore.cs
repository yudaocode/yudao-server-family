using StackExchange.Redis;

namespace Yudao.Framework.Protection.Idempotent;

/// <summary>
/// 幂等的 Redis 访问，对应 Java IdempotentRedisDAO：键 <c>idempotent:{key}</c>，值为空串，SET NX 带过期时间。
/// </summary>
public sealed class RedisIdempotentStore(IConnectionMultiplexer redis) : IIdempotentStore
{
    /// <summary>Redis 键前缀，对应 Java IdempotentRedisDAO 的 <c>idempotent:%s</c>。</summary>
    public const string KeyPrefix = "idempotent:";

    private static readonly long MaxTimeoutMillis = (long)TimeSpan.MaxValue.TotalMilliseconds;

    /// <summary>幂等键：<c>idempotent:{key}</c>。</summary>
    public static string FormatKey(string key) => KeyPrefix + key;

    public async Task<bool> SetIfAbsentAsync(string key, long timeoutMillis, CancellationToken cancellationToken)
    {
        // Java toMillis 溢出时取 long 上限；TimeSpan 放不下的超时按它的上限计
        var timeout = TimeSpan.FromMilliseconds(Math.Min(timeoutMillis, MaxTimeoutMillis));
        return await redis.GetDatabase().StringSetAsync(FormatKey(key), "", timeout, When.NotExists).WaitAsync(cancellationToken).ConfigureAwait(false);
    }

    public async Task DeleteAsync(string key, CancellationToken cancellationToken) =>
        await redis.GetDatabase().KeyDeleteAsync(FormatKey(key)).WaitAsync(cancellationToken).ConfigureAwait(false);
}
