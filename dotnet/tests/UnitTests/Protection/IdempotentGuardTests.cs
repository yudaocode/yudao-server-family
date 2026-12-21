using Microsoft.Extensions.Logging.Abstractions;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Protection;
using Yudao.Framework.Protection.Idempotent;

namespace Yudao.UnitTests.Protection;

/// <summary>
/// 幂等检查（Java IdempotentAspect 的对应）：SET NX 占位、900 与文案、超时后放行、异常删除 Key、成功保留 Key。
/// 存储用内存实现，过期按手动时钟；Redis 命令本身不在单测里执行。
/// </summary>
public class IdempotentGuardTests
{
    private readonly FakeClock _clock = new();
    private readonly InMemoryIdempotentStore _store;
    private readonly IdempotentGuard _guard;

    public IdempotentGuardTests()
    {
        _store = new InMemoryIdempotentStore(_clock);
        _guard = new IdempotentGuard(_store, NullLogger<IdempotentGuard>.Instance);
    }

    private static KeyContext Context(string method = "M") => new() { Method = method, Args = ["a", 1] };

    private static readonly string DefaultKey = ProtectionKeys.Md5("Ma,1");

    [Fact]
    public async Task SecondRequestWithinTimeoutIsRejectedWith900()
    {
        var options = new IdempotentOptions { TimeoutMillis = 5_000 };
        await _guard.AcquireAsync(options, Context(), CancellationToken.None);
        var error = await Assert.ThrowsAsync<ServiceException>(() => _guard.AcquireAsync(options, Context(), CancellationToken.None));
        Assert.Equal(900, error.Code);
        Assert.Equal("重复请求，请稍后重试", error.Message);
        Assert.Equal(2, _store.Sets.Count);
        Assert.All(_store.Sets, set => Assert.Equal((DefaultKey, 5_000L), set));
    }

    [Fact]
    public async Task UsesCustomMessage()
    {
        var options = new IdempotentOptions { Message = "正在处理中" };
        await _guard.AcquireAsync(options, Context(), CancellationToken.None);
        var error = await Assert.ThrowsAsync<ServiceException>(() => _guard.AcquireAsync(options, Context(), CancellationToken.None));
        Assert.Equal((900, "正在处理中"), (error.Code, error.Message));
    }

    [Fact]
    public async Task RequestIsAcceptedAgainAfterTimeoutEvenIfBusinessSucceeded()
    {
        var options = new IdempotentOptions { TimeoutMillis = 1_000 };
        await _guard.RunAsync(options, Context(), () => Task.FromResult(1), CancellationToken.None);
        Assert.True(_store.Contains(DefaultKey));
        Assert.Empty(_store.Deleted);

        _clock.Advance(999);
        await Assert.ThrowsAsync<ServiceException>(() => _guard.AcquireAsync(options, Context(), CancellationToken.None));
        _clock.Advance(1);
        await _guard.AcquireAsync(options, Context(), CancellationToken.None);
    }

    [Fact]
    public async Task SuccessReturnsBusinessResultAndKeepsKey()
    {
        var result = await _guard.RunAsync(new IdempotentOptions(), Context(), () => Task.FromResult("done"), CancellationToken.None);
        Assert.Equal("done", result);
        Assert.True(_store.Contains(DefaultKey));
    }

    [Fact]
    public async Task BusinessExceptionDeletesKeyAndPropagatesTheOriginalError()
    {
        var failure = new InvalidOperationException("boom");
        var error = await Assert.ThrowsAsync<InvalidOperationException>(() =>
            _guard.RunAsync<int>(new IdempotentOptions(), Context(), () => throw failure, CancellationToken.None));
        Assert.Same(failure, error);
        Assert.Equal(DefaultKey, Assert.Single(_store.Deleted));
        Assert.False(_store.Contains(DefaultKey));

        // Key 已删除，重试可以再次执行
        await _guard.RunAsync(new IdempotentOptions(), Context(), () => Task.FromResult(1), CancellationToken.None);
    }

    [Fact]
    public async Task AsynchronousBusinessFailureAndCancellationAlsoDeleteKey()
    {
        await Assert.ThrowsAsync<ServiceException>(() =>
            _guard.RunAsync<int>(new IdempotentOptions(), Context("a"), async () =>
            {
                await Task.Yield();
                throw new ServiceException(1, "业务错误");
            }, CancellationToken.None));
        await Assert.ThrowsAsync<OperationCanceledException>(() =>
            _guard.RunAsync<int>(new IdempotentOptions(), Context("b"), () => throw new OperationCanceledException(), CancellationToken.None));
        string[] expected = [ProtectionKeys.Md5("aa,1"), ProtectionKeys.Md5("ba,1")];
        Assert.Equal(expected, _store.Deleted);
    }

    [Fact]
    public async Task KeepsKeyWhenDeleteKeyWhenExceptionIsFalse()
    {
        var options = new IdempotentOptions { DeleteKeyWhenException = false };
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            _guard.RunAsync<int>(options, Context(), () => throw new InvalidOperationException("boom"), CancellationToken.None));
        Assert.Empty(_store.Deleted);
        var error = await Assert.ThrowsAsync<ServiceException>(() => _guard.AcquireAsync(options, Context(), CancellationToken.None));
        Assert.Equal(900, error.Code);
    }

    [Fact]
    public async Task FailingToDeleteKeyDoesNotMaskTheBusinessError()
    {
        _store.DeleteError = new TimeoutException("redis down");
        var failure = new ServiceException(1_001, "业务错误");
        var error = await Assert.ThrowsAsync<ServiceException>(() =>
            _guard.RunAsync<int>(new IdempotentOptions(), Context(), () => throw failure, CancellationToken.None));
        Assert.Same(failure, error);
    }

    [Fact]
    public async Task DeletionIgnoresRequestCancellation()
    {
        using var cancellation = new CancellationTokenSource();
        var options = new IdempotentOptions();
        var idempotentLock = await _guard.AcquireAsync(options, Context(), cancellation.Token);
        await cancellation.CancelAsync();
        await idempotentLock.FailAsync();
        Assert.Equal(DefaultKey, Assert.Single(_store.Deleted));
    }

    [Fact]
    public async Task KeyComesFromResolverAndSeparatesCallers()
    {
        var options = new IdempotentOptions { KeyResolver = new UserKeyResolver() };
        var one = new KeyContext { Method = "M", Args = ["a"], LoginUserId = 1, LoginUserType = 2 };
        var two = one with { LoginUserId = 2 };
        var first = await _guard.AcquireAsync(options, one, CancellationToken.None);
        var second = await _guard.AcquireAsync(options, two, CancellationToken.None);
        await Assert.ThrowsAsync<ServiceException>(() => _guard.AcquireAsync(options, one, CancellationToken.None));
        Assert.Equal(ProtectionKeys.Md5("Ma12"), first.Key);
        Assert.Equal(ProtectionKeys.Md5("Ma22"), second.Key);
    }

    [Fact]
    public async Task InvalidTimeoutIsASystemErrorAndNeverReachesTheStore()
    {
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            _guard.AcquireAsync(new IdempotentOptions { TimeoutMillis = 0 }, Context(), CancellationToken.None));
        Assert.Empty(_store.Sets);
    }

    [Fact]
    public void RedisKeyFollowsJavaFormat() => Assert.Equal("idempotent:abc", RedisIdempotentStore.FormatKey("abc"));
}
