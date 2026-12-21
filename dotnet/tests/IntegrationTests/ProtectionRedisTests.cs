using System.Security.Cryptography;
using StackExchange.Redis;
using Xunit;
using Yudao.Framework.Protection.Idempotent;
using Yudao.Framework.Protection.Ratelimiter;

namespace Yudao.IntegrationTests;

/// <summary>
/// 限流与幂等的 Redis 存储在真 Redis 上的行为（本轮独立的 Redis 容器）：限流脚本的 Redisson 数据结构、窗口内计数与过期，幂等的 SET NX 与过期。
/// </summary>
public sealed class ProtectionRedisTests(ServerFixture fixture)
{
    private static CancellationToken Ct => Http.Ct;

    private static string NewKey() => "it-protection-" + Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(6));

    [Fact]
    public async Task RateLimiterCountsWithinWindowAndKeepsRedissonLayout()
    {
        var store = new RedisRateLimiterStore(fixture.Redis);
        var key = NewKey();
        var name = RedisRateLimiterStore.FormatKey(key);
        var db = fixture.Redis.GetDatabase();
        try
        {
            Assert.True(await store.TryAcquireAsync(key, 2, 60, Ct));
            Assert.True(await store.TryAcquireAsync(key, 2, 60, Ct));
            Assert.False(await store.TryAcquireAsync(key, 2, 60, Ct));

            var config = (await db.HashGetAllAsync(name)).ToDictionary(e => (string)e.Name!, e => (string)e.Value!);
            Assert.Equal(new Dictionary<string, string> { ["rate"] = "2", ["interval"] = "60000", ["type"] = "0" }, config);
            Assert.Equal("0", (string?)await db.StringGetAsync("{" + name + "}:value"));
            Assert.Equal(2, await db.SortedSetLengthAsync("{" + name + "}:permits"));
            var ttl = await db.KeyTimeToLiveAsync(name);
            Assert.NotNull(ttl);
            Assert.InRange(ttl.Value, TimeSpan.FromSeconds(1), TimeSpan.FromSeconds(60));

            // 配置不同（次数改为 3）：照 Redisson setRate 覆盖配置、清空额度，重新计数
            Assert.True(await store.TryAcquireAsync(key, 3, 60, Ct));
            Assert.Equal("3", (string?)await db.HashGetAsync(name, "rate"));
            Assert.Equal("2", (string?)await db.StringGetAsync("{" + name + "}:value"));
        }
        finally
        {
            await db.KeyDeleteAsync([name, "{" + name + "}:value", "{" + name + "}:permits"]);
        }
    }

    [Fact]
    public async Task RateLimiterReleasesPermitsAfterWindow()
    {
        var store = new RedisRateLimiterStore(fixture.Redis);
        var key = NewKey();
        var name = RedisRateLimiterStore.FormatKey(key);
        try
        {
            Assert.True(await store.TryAcquireAsync(key, 1, 1, Ct));
            Assert.False(await store.TryAcquireAsync(key, 1, 1, Ct));
            await Task.Delay(TimeSpan.FromMilliseconds(1300), Ct);
            Assert.True(await store.TryAcquireAsync(key, 1, 1, Ct));
        }
        finally
        {
            await fixture.Redis.GetDatabase().KeyDeleteAsync([name, "{" + name + "}:value", "{" + name + "}:permits"]);
        }
    }

    [Fact]
    public async Task IdempotentSetIfAbsentExpiresAndDeletes()
    {
        var store = new RedisIdempotentStore(fixture.Redis);
        var key = NewKey();
        var db = fixture.Redis.GetDatabase();
        try
        {
            Assert.True(await store.SetIfAbsentAsync(key, 60_000, Ct));
            Assert.False(await store.SetIfAbsentAsync(key, 60_000, Ct));
            Assert.Equal("", (string?)await db.StringGetAsync(RedisIdempotentStore.FormatKey(key)));
            var ttl = await db.KeyTimeToLiveAsync(RedisIdempotentStore.FormatKey(key));
            Assert.NotNull(ttl);
            Assert.InRange(ttl.Value, TimeSpan.FromSeconds(1), TimeSpan.FromSeconds(60));

            await store.DeleteAsync(key, Ct);
            Assert.True(await store.SetIfAbsentAsync(key, 300, Ct));
            await Task.Delay(TimeSpan.FromMilliseconds(600), Ct);
            Assert.True(await store.SetIfAbsentAsync(key, 60_000, Ct));
        }
        finally
        {
            await db.KeyDeleteAsync(RedisIdempotentStore.FormatKey(key));
        }
    }
}
