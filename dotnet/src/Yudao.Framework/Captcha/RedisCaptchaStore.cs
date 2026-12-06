using StackExchange.Redis;

namespace Yudao.Framework.Captcha;

/// <summary>
/// 基于 Redis 的验证码存储：SET EX、GETDEL、DEL。
/// </summary>
public sealed class RedisCaptchaStore : ICaptchaStore
{
    private readonly IConnectionMultiplexer _redis;

    public RedisCaptchaStore(IConnectionMultiplexer redis)
    {
        _redis = redis;
    }

    public async Task SetAsync(string key, string value, TimeSpan ttl, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        await _redis.GetDatabase().StringSetAsync(key, value, ttl).WaitAsync(ct).ConfigureAwait(false);
    }

    public async Task<string?> TakeAsync(string key, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        RedisValue value = await _redis.GetDatabase().StringGetDeleteAsync(key).WaitAsync(ct).ConfigureAwait(false);
        return value.IsNull ? null : (string?)value;
    }

    public async Task<bool> DeleteAsync(string key, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        return await _redis.GetDatabase().KeyDeleteAsync(key).WaitAsync(ct).ConfigureAwait(false);
    }
}
