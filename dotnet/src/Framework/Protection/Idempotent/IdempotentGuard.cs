using Microsoft.Extensions.Logging;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Exceptions;

namespace Yudao.Framework.Protection.Idempotent;

/// <summary>
/// 幂等的参数，对应 Java <c>@Idempotent</c> 的各属性。
/// </summary>
public sealed record IdempotentOptions
{
    /// <summary>幂等超时的毫秒数（Java <c>timeUnit.toMillis(timeout)</c>），默认 1 秒；超过它请求还是会进来。</summary>
    public long TimeoutMillis { get; init; } = 1000;

    /// <summary>正在执行中的提示。</summary>
    public string Message { get; init; } = GlobalErrorCodes.RepeatedRequests.Msg;

    /// <summary>Key 解析器，默认全局级别。</summary>
    public IKeyResolver KeyResolver { get; init; } = new DefaultKeyResolver();

    /// <summary>传给表达式解析器的参数。</summary>
    public string KeyArg { get; init; } = "";

    /// <summary>Java <c>deleteKeyWhenException</c>：业务异常时删除 Key，避免下次请求无法正常执行；默认 true。</summary>
    public bool DeleteKeyWhenException { get; init; } = true;

    /// <summary>选项不合法时按系统异常处理。</summary>
    internal void Validate()
    {
        if (TimeoutMillis < 1)
        {
            throw new InvalidOperationException("幂等超时时间必须至少 1 毫秒");
        }
    }
}

/// <summary>
/// 幂等的存储，对应 Java IdempotentRedisDAO。
/// </summary>
public interface IIdempotentStore
{
    /// <summary>不存在才写入并设置过期，写入为 true，已存在为 false。</summary>
    Task<bool> SetIfAbsentAsync(string key, long timeoutMillis, CancellationToken cancellationToken);

    /// <summary>删除 Key。</summary>
    Task DeleteAsync(string key, CancellationToken cancellationToken);
}

/// <summary>
/// 幂等检查，对应 Java IdempotentAspect：解析 Key，SET NX 加锁；已存在抛 <see cref="ServiceException"/>（900，特性文案）；
/// 加锁成功后执行业务，业务失败且 <see cref="IdempotentOptions.DeleteKeyWhenException"/> 为 true 时删除 Key。成功不删 Key，到期自然失效。
/// </summary>
public sealed partial class IdempotentGuard(IIdempotentStore store, ILogger<IdempotentGuard> logger)
{
    /// <summary>
    /// 锁定 Key，返回的 <see cref="IdempotentLock"/> 在业务失败时调用 <see cref="IdempotentLock.FailAsync"/>。重复请求抛 900，选项不合法按系统异常。
    /// </summary>
    public async Task<IdempotentLock> AcquireAsync(IdempotentOptions options, KeyContext key, CancellationToken cancellationToken)
    {
        options.Validate();
        var resolved = options.KeyResolver.Resolve(key, options.KeyArg);
        var locked = await store.SetIfAbsentAsync(resolved, options.TimeoutMillis, cancellationToken).ConfigureAwait(false);
        if (!locked)
        {
            LogRepeated(logger, key.Method);
            throw new ServiceException(GlobalErrorCodes.RepeatedRequests.Code, options.Message);
        }
        return new IdempotentLock(this, resolved, options.DeleteKeyWhenException);
    }

    /// <summary>加锁后执行 <paramref name="body"/>；抛出任何异常（含取消）时按选项删除 Key，再原样抛出。</summary>
    public async Task<T> RunAsync<T>(IdempotentOptions options, KeyContext key, Func<Task<T>> body, CancellationToken cancellationToken)
    {
        var idempotentLock = await AcquireAsync(options, key, cancellationToken).ConfigureAwait(false);
        try
        {
            return await body().ConfigureAwait(false);
        }
        catch
        {
            await idempotentLock.FailAsync().ConfigureAwait(false);
            throw;
        }
    }

    /// <summary>
    /// 与 Java 的差异：删除 Key 失败（Redis 故障）只记日志，不覆盖业务错误。删除不跟随请求取消，请求中止时也要把 Key 删掉。
    /// </summary>
    internal async Task DeleteQuietlyAsync(string key)
    {
        try
        {
            await store.DeleteAsync(key, CancellationToken.None).ConfigureAwait(false);
        }
#pragma warning disable CA1031 // 删除失败只记应用日志，保留业务的原始错误
        catch (Exception exception)
#pragma warning restore CA1031
        {
            LogDeleteFailed(logger, SafeExceptionText.Of(exception));
        }
    }

    // 只记方法，不记参数：参数可能很长或含敏感输入
    [LoggerMessage(Level = LogLevel.Information, Message = "[aroundPointCut] 存在重复请求 method={Method}")]
    private static partial void LogRepeated(ILogger logger, string method);

    [LoggerMessage(Level = LogLevel.Warning, Message = "[aroundPointCut] 删除幂等 Key 失败 error={Error}")]
    private static partial void LogDeleteFailed(ILogger logger, string error);
}

/// <summary>
/// 一次加锁成功的幂等占位。业务失败时调用 <see cref="FailAsync"/>：<c>DeleteKeyWhenException</c> 为 true 才删除 Key。
/// </summary>
public sealed class IdempotentLock
{
    private readonly IdempotentGuard _guard;
    private readonly string _key;
    private readonly bool _deleteWhenFailed;

    internal IdempotentLock(IdempotentGuard guard, string key, bool deleteWhenFailed)
    {
        _guard = guard;
        _key = key;
        _deleteWhenFailed = deleteWhenFailed;
    }

    /// <summary>解析出的 Key（不含 Redis 前缀）。</summary>
    public string Key => _key;

    /// <summary>业务失败：按选项删除 Key。</summary>
    public Task FailAsync() => _deleteWhenFailed ? _guard.DeleteQuietlyAsync(_key) : Task.CompletedTask;
}
