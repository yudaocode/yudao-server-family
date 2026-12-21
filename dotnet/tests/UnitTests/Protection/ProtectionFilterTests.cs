using Microsoft.Extensions.DependencyInjection;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Protection;
using Yudao.Framework.Protection.Idempotent;
using Yudao.Framework.Protection.Ratelimiter;

namespace Yudao.UnitTests.Protection;

/// <summary>
/// <c>[RateLimiter]</c>、<c>[Idempotent]</c> 两个特性作为 Action 过滤器的整条路径：从执行上下文取方法签名、实参、登录用户与客户端 IP，
/// 经 <c>AddYudaoProtection</c> 注册的服务与 Key 解析器，到内存存储。
/// </summary>
public class ProtectionFilterTests : IDisposable
{
    private readonly FakeClock _clock = new();
    private readonly InMemoryRateLimiterStore _limiterStore;
    private readonly InMemoryIdempotentStore _idempotentStore;
    private readonly ServiceProvider _services;

    public ProtectionFilterTests()
    {
        _limiterStore = new InMemoryRateLimiterStore(_clock);
        _idempotentStore = new InMemoryIdempotentStore(_clock);
        _services = new ServiceCollection()
            .AddLogging()
            .AddSingleton<IRateLimiterStore>(_limiterStore)
            .AddSingleton<IIdempotentStore>(_idempotentStore)
            .AddYudaoProtection()
            .BuildServiceProvider();
    }

    public void Dispose()
    {
        _services.Dispose();
        GC.SuppressFinalize(this);
    }

    private static string KeyOf(string argsText, string suffix = "") => ProtectionKeys.Md5(FilterHarness.Signature + argsText + suffix);

    [Fact]
    public async Task RateLimiterBlocksTheSecondCallAndNeverRunsTheAction()
    {
        var attribute = new RateLimiterAttribute { Count = 1, Message = "慢一点" };
        var first = new FilterHarness(_services);
        await attribute.OnActionExecutionAsync(first.Context, first.Next);
        Assert.Equal(1, first.Invocations);

        var second = new FilterHarness(_services);
        var error = await Assert.ThrowsAsync<ServiceException>(() => attribute.OnActionExecutionAsync(second.Context, second.Next));
        Assert.Equal((429, "慢一点"), (error.Code, error.Message));
        Assert.Equal(0, second.Invocations);
    }

    [Fact]
    public async Task RateLimiterDefaultsAreGlobal100PerSecondKeyedBySignatureAndArguments()
    {
        var harness = new FilterHarness(_services, userId: 1, clientIp: "10.0.0.9", name: "x", count: 5);
        await new RateLimiterAttribute().OnActionExecutionAsync(harness.Context, harness.Next);

        // 第三个形参是 [FromServices]，不参与 Key（空串）
        var call = Assert.Single(_limiterStore.Calls);
        Assert.Equal((KeyOf("x,5,"), 100, 1L), call);
    }

    [Theory]
    [InlineData(TimeUnit.Seconds, 30, 30L)]
    [InlineData(TimeUnit.Minutes, 2, 120L)]
    [InlineData(TimeUnit.Milliseconds, 1500, 1L)]
    public async Task RateLimiterConvertsTimeAndUnitToWholeSeconds(TimeUnit unit, int time, long seconds)
    {
        var harness = new FilterHarness(_services);
        await new RateLimiterAttribute { Time = time, TimeUnit = unit, Count = 7 }.OnActionExecutionAsync(harness.Context, harness.Next);
        var call = Assert.Single(_limiterStore.Calls);
        Assert.Equal((7, seconds), (call.Count, call.IntervalSeconds));
    }

    [Fact]
    public async Task RateLimiterWindowShorterThanOneSecondIsASystemError()
    {
        var harness = new FilterHarness(_services);
        var attribute = new RateLimiterAttribute { Time = 500, TimeUnit = TimeUnit.Milliseconds };
        await Assert.ThrowsAsync<InvalidOperationException>(() => attribute.OnActionExecutionAsync(harness.Context, harness.Next));
        Assert.Equal(0, harness.Invocations);
        Assert.Empty(_limiterStore.Calls);
    }

    [Fact]
    public async Task RateLimiterUserLevelSeparatesUsers()
    {
        var attribute = new RateLimiterAttribute { Count = 1, KeyResolver = typeof(UserKeyResolver) };
        var firstUser = new FilterHarness(_services, userId: 1);
        await attribute.OnActionExecutionAsync(firstUser.Context, firstUser.Next);
        var other = new FilterHarness(_services, userId: 2);
        await attribute.OnActionExecutionAsync(other.Context, other.Next);
        var again = new FilterHarness(_services, userId: 1);
        await Assert.ThrowsAsync<ServiceException>(() => attribute.OnActionExecutionAsync(again.Context, again.Next));

        string[] expected = [KeyOf("x,5,", "12"), KeyOf("x,5,", "22"), KeyOf("x,5,", "12")];
        Assert.Equal(expected, _limiterStore.Calls.Select(call => call.Key));
    }

    [Fact]
    public async Task RateLimiterAnonymousUserLevelKeyUsesNull()
    {
        var harness = new FilterHarness(_services);
        await new RateLimiterAttribute { KeyResolver = typeof(UserKeyResolver) }.OnActionExecutionAsync(harness.Context, harness.Next);
        Assert.Equal(KeyOf("x,5,", "nullnull"), Assert.Single(_limiterStore.Calls).Key);
    }

    [Fact]
    public async Task RateLimiterClientIpLevelUsesTheRemoteAddress()
    {
        var harness = new FilterHarness(_services, clientIp: "10.0.0.9");
        await new RateLimiterAttribute { KeyResolver = typeof(ClientIpKeyResolver) }.OnActionExecutionAsync(harness.Context, harness.Next);
        Assert.Equal(KeyOf("x,5,", "10.0.0.9"), Assert.Single(_limiterStore.Calls).Key);
    }

    [Fact]
    public async Task RateLimiterServerLevelUsesHostAndProcess()
    {
        var harness = new FilterHarness(_services);
        await new RateLimiterAttribute { KeyResolver = typeof(ServerNodeKeyResolver) }.OnActionExecutionAsync(harness.Context, harness.Next);
        Assert.Equal(KeyOf("x,5,", ProtectionKeys.CurrentNode), Assert.Single(_limiterStore.Calls).Key);
    }

    [Fact]
    public async Task RateLimiterExpressionLevelUsesTheRegisteredEvaluator()
    {
        using var services = new ServiceCollection()
            .AddLogging()
            .AddSingleton<IRateLimiterStore>(_limiterStore)
            .AddSingleton<IIdempotentStore>(_idempotentStore)
            .AddSingleton<IKeyExpressionEvaluator>(new DelegateKeyExpressionEvaluator((key, keyArg) => keyArg + "-" + key.Args[0]))
            .AddYudaoProtection()
            .BuildServiceProvider();
        var harness = new FilterHarness(services, name: "alice");
        await new RateLimiterAttribute { KeyResolver = typeof(ExpressionKeyResolver), KeyArg = "sms" }.OnActionExecutionAsync(harness.Context, harness.Next);
        Assert.Equal("sms-alice", Assert.Single(_limiterStore.Calls).Key);
    }

    [Fact]
    public async Task IdempotentRejectsDuplicateWhileKeyIsHeld()
    {
        var attribute = new IdempotentAttribute { Timeout = 2, TimeUnit = TimeUnit.Minutes };
        var first = new FilterHarness(_services);
        await attribute.OnActionExecutionAsync(first.Context, first.Next);
        Assert.Equal(1, first.Invocations);
        Assert.Equal((KeyOf("x,5,"), 120_000L), Assert.Single(_idempotentStore.Sets));
        Assert.Empty(_idempotentStore.Deleted);

        var second = new FilterHarness(_services);
        var error = await Assert.ThrowsAsync<ServiceException>(() => attribute.OnActionExecutionAsync(second.Context, second.Next));
        Assert.Equal((900, "重复请求，请稍后重试"), (error.Code, error.Message));
        Assert.Equal(0, second.Invocations);
    }

    [Fact]
    public async Task IdempotentDefaultsAreOneSecondGlobal()
    {
        var harness = new FilterHarness(_services);
        await new IdempotentAttribute().OnActionExecutionAsync(harness.Context, harness.Next);
        Assert.Equal((KeyOf("x,5,"), 1000L), Assert.Single(_idempotentStore.Sets));
    }

    [Fact]
    public async Task IdempotentDeletesKeyWhenTheActionFails()
    {
        var attribute = new IdempotentAttribute { Message = "处理中" };
        var failing = new FilterHarness(_services) { ActionFailure = new InvalidOperationException("boom") };
        await attribute.OnActionExecutionAsync(failing.Context, failing.Next);
        Assert.Equal(KeyOf("x,5,"), Assert.Single(_idempotentStore.Deleted));

        // Key 已删除，下一次请求可以执行
        var retry = new FilterHarness(_services);
        await attribute.OnActionExecutionAsync(retry.Context, retry.Next);
        Assert.Equal(1, retry.Invocations);
    }

    [Fact]
    public async Task IdempotentDeletesKeyWhenNextThrowsAndRethrows()
    {
        var failure = new InvalidOperationException("boom");
        var harness = new FilterHarness(_services) { Throw = failure };
        var error = await Assert.ThrowsAsync<InvalidOperationException>(() => new IdempotentAttribute().OnActionExecutionAsync(harness.Context, harness.Next));
        Assert.Same(failure, error);
        Assert.Equal(KeyOf("x,5,"), Assert.Single(_idempotentStore.Deleted));
    }

    [Fact]
    public async Task IdempotentKeepsKeyOnFailureWhenDeletionIsDisabled()
    {
        var attribute = new IdempotentAttribute { DeleteKeyWhenException = false };
        var failing = new FilterHarness(_services) { ActionFailure = new InvalidOperationException("boom") };
        await attribute.OnActionExecutionAsync(failing.Context, failing.Next);
        Assert.Empty(_idempotentStore.Deleted);

        var retry = new FilterHarness(_services);
        var error = await Assert.ThrowsAsync<ServiceException>(() => attribute.OnActionExecutionAsync(retry.Context, retry.Next));
        Assert.Equal(900, error.Code);
    }

    [Fact]
    public async Task IdempotentUserLevelAllowsDifferentUsersAtTheSameTime()
    {
        var attribute = new IdempotentAttribute { KeyResolver = typeof(UserKeyResolver) };
        var one = new FilterHarness(_services, userId: 1);
        var two = new FilterHarness(_services, userId: 2);
        await attribute.OnActionExecutionAsync(one.Context, one.Next);
        await attribute.OnActionExecutionAsync(two.Context, two.Next);
        Assert.Equal(1, one.Invocations);
        Assert.Equal(1, two.Invocations);
        Assert.True(_idempotentStore.Contains(KeyOf("x,5,", "12")));
        Assert.True(_idempotentStore.Contains(KeyOf("x,5,", "22")));
    }

    [Fact]
    public async Task IdempotentIgnoresKeyAfterTimeout()
    {
        var attribute = new IdempotentAttribute();
        var first = new FilterHarness(_services);
        await attribute.OnActionExecutionAsync(first.Context, first.Next);
        _clock.Advance(1_000);
        var second = new FilterHarness(_services);
        await attribute.OnActionExecutionAsync(second.Context, second.Next);
        Assert.Equal(1, second.Invocations);
    }

    [Fact]
    public void FiltersRunAfterPermissionCheckWithDefaultOrderZero()
    {
        Assert.Equal(0, new RateLimiterAttribute().Order);
        Assert.Equal(0, new IdempotentAttribute().Order);
    }

    [Fact]
    public void AddYudaoProtectionRegistersResolversAndServicesAndKeepsExistingStores()
    {
        Assert.Same(_limiterStore, _services.GetRequiredService<IRateLimiterStore>());
        Assert.Same(_idempotentStore, _services.GetRequiredService<IIdempotentStore>());
        Assert.NotNull(_services.GetRequiredService<RateLimiterService>());
        Assert.NotNull(_services.GetRequiredService<IdempotentGuard>());
        Assert.NotNull(_services.GetRequiredService<DefaultKeyResolver>());
        Assert.NotNull(_services.GetRequiredService<UserKeyResolver>());
        Assert.NotNull(_services.GetRequiredService<ClientIpKeyResolver>());
        Assert.NotNull(_services.GetRequiredService<ServerNodeKeyResolver>());
        Assert.NotNull(_services.GetRequiredService<ExpressionKeyResolver>());
    }

    [Fact]
    public void AddYudaoProtectionRejectsNullConnection() =>
        Assert.Throws<ArgumentNullException>(() => { _ = new ServiceCollection().AddYudaoProtection(null!); });
}
