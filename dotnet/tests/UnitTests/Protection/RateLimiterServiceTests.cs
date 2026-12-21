using Microsoft.Extensions.Logging.Abstractions;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Protection;
using Yudao.Framework.Protection.Ratelimiter;

namespace Yudao.UnitTests.Protection;

/// <summary>
/// 限流检查（Java RateLimiterAspect 的对应）：Key 解析、取许可、429 与文案、选项校验。
/// 存储用内存实现，窗口语义同 Redisson；Redis 脚本本身不在单测里执行。
/// </summary>
public class RateLimiterServiceTests
{
    private readonly FakeClock _clock = new();
    private readonly InMemoryRateLimiterStore _store;
    private readonly RateLimiterService _service;

    public RateLimiterServiceTests()
    {
        _store = new InMemoryRateLimiterStore(_clock);
        _service = new RateLimiterService(_store, NullLogger<RateLimiterService>.Instance);
    }

    private static KeyContext Context(string method = "M", long? userId = null) => new()
    {
        Method = method,
        Args = ["a"],
        LoginUserId = userId,
        LoginUserType = userId is null ? null : 2,
        ClientIp = "1.2.3.4",
    };

    [Fact]
    public async Task AllowsCountRequestsInWindowThenRejectsWith429()
    {
        var options = new RateLimiterOptions { IntervalSeconds = 10, Count = 3 };
        for (var i = 0; i < 3; i++)
        {
            await _service.CheckAsync(options, Context(), CancellationToken.None);
        }
        var error = await Assert.ThrowsAsync<ServiceException>(() => _service.CheckAsync(options, Context(), CancellationToken.None));
        Assert.Equal(429, error.Code);
        Assert.Equal("请求过于频繁，请稍后重试", error.Message);
    }

    [Fact]
    public async Task WindowSlidesSoPermitsReturnOneIntervalAfterTheyWereGranted()
    {
        var options = new RateLimiterOptions { IntervalSeconds = 10, Count = 2 };
        await _service.CheckAsync(options, Context(), CancellationToken.None);
        _clock.Advance(4_000);
        await _service.CheckAsync(options, Context(), CancellationToken.None);
        await Assert.ThrowsAsync<ServiceException>(() => _service.CheckAsync(options, Context(), CancellationToken.None));

        // 第一个许可在 10 秒时归还，第二个还没有
        _clock.Advance(6_000);
        await _service.CheckAsync(options, Context(), CancellationToken.None);
        await Assert.ThrowsAsync<ServiceException>(() => _service.CheckAsync(options, Context(), CancellationToken.None));

        _clock.Advance(4_000);
        await _service.CheckAsync(options, Context(), CancellationToken.None);
    }

    [Fact]
    public async Task RejectedRequestsDoNotConsumePermits()
    {
        var options = new RateLimiterOptions { IntervalSeconds = 10, Count = 1 };
        await _service.CheckAsync(options, Context(), CancellationToken.None);
        for (var i = 0; i < 5; i++)
        {
            _clock.Advance(1_000);
            await Assert.ThrowsAsync<ServiceException>(() => _service.CheckAsync(options, Context(), CancellationToken.None));
        }
        _clock.Advance(5_000);
        await _service.CheckAsync(options, Context(), CancellationToken.None);
    }

    [Fact]
    public async Task UsesCustomMessageAndFallsBackToDefaultWhenBlank()
    {
        var custom = new RateLimiterOptions { Count = 1, Message = "慢一点" };
        await _service.CheckAsync(custom, Context("custom"), CancellationToken.None);
        var error = await Assert.ThrowsAsync<ServiceException>(() => _service.CheckAsync(custom, Context("custom"), CancellationToken.None));
        Assert.Equal((429, "慢一点"), (error.Code, error.Message));

        var blank = new RateLimiterOptions { Count = 1, Message = "  \t" };
        await _service.CheckAsync(blank, Context("blank"), CancellationToken.None);
        error = await Assert.ThrowsAsync<ServiceException>(() => _service.CheckAsync(blank, Context("blank"), CancellationToken.None));
        Assert.Equal((429, "请求过于频繁，请稍后重试"), (error.Code, error.Message));
    }

    [Fact]
    public async Task DefaultsAre100PerSecondWithGlobalResolver()
    {
        await _service.CheckAsync(new RateLimiterOptions(), Context(), CancellationToken.None);
        var call = Assert.Single(_store.Calls);
        Assert.Equal((ProtectionKeys.Md5("Ma"), 100, 1L), call);
    }

    [Fact]
    public async Task KeyComesFromResolverAndSeparatesCallers()
    {
        var options = new RateLimiterOptions { Count = 1, KeyResolver = new UserKeyResolver() };
        await _service.CheckAsync(options, Context(userId: 1), CancellationToken.None);
        await _service.CheckAsync(options, Context(userId: 2), CancellationToken.None);
        await Assert.ThrowsAsync<ServiceException>(() => _service.CheckAsync(options, Context(userId: 1), CancellationToken.None));
        string[] expected = [ProtectionKeys.Md5("Ma12"), ProtectionKeys.Md5("Ma22"), ProtectionKeys.Md5("Ma12")];
        Assert.Equal(expected, _store.Calls.Select(call => call.Key));
    }

    [Fact]
    public async Task ExpressionKeyIsPassedToStoreWithoutHashing()
    {
        var evaluator = new DelegateKeyExpressionEvaluator((_, keyArg) => "order:" + keyArg);
        var options = new RateLimiterOptions { Count = 1, KeyResolver = new ExpressionKeyResolver(evaluator), KeyArg = "42" };
        await _service.CheckAsync(options, Context(), CancellationToken.None);
        Assert.Equal("order:42", Assert.Single(_store.Calls).Key);
    }

    [Fact]
    public async Task InvalidOptionsAreSystemErrorsAndNeverReachTheStore()
    {
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            _service.CheckAsync(new RateLimiterOptions { IntervalSeconds = 0 }, Context(), CancellationToken.None));
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            _service.CheckAsync(new RateLimiterOptions { Count = 0 }, Context(), CancellationToken.None));
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            _service.CheckAsync(new RateLimiterOptions { IntervalSeconds = long.MaxValue }, Context(), CancellationToken.None));
        Assert.Empty(_store.Calls);
    }

    [Fact]
    public async Task StoreFailuresPropagateAsSystemErrors()
    {
        _store.Error = new TimeoutException("redis down");
        var error = await Assert.ThrowsAsync<TimeoutException>(() =>
            _service.CheckAsync(new RateLimiterOptions(), Context(), CancellationToken.None));
        Assert.Equal("redis down", error.Message);
    }

    [Fact]
    public void RedisKeysFollowJavaFormatAndRedissonSuffixes()
    {
        Assert.Equal("rate_limiter:abc", RedisRateLimiterStore.FormatKey("abc"));
        Assert.Equal("{rate_limiter:abc}:value", RedisRateLimiterStore.SuffixName("rate_limiter:abc", "value"));
        Assert.Equal("{rate_limiter:abc}:permits", RedisRateLimiterStore.SuffixName("rate_limiter:abc", "permits"));
    }
}
