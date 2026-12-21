using System.Globalization;
using Microsoft.AspNetCore.Http;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Sse;

/// <summary>
/// 一条 SSE 连接（SseConnection）。同一连接的写出由发送锁串行化，等锁超过发送超时时间即跳过；每次写出带发送超时，写完立即刷出。
/// </summary>
[System.Diagnostics.CodeAnalysis.SuppressMessage("Design", "CA1001:Types that own disposable fields should be disposable",
    Justification = "发送锁 SemaphoreSlim 不取用 AvailableWaitHandle，不占非托管资源；连接移除后发送方可能仍持有引用，不能释放")]
internal sealed class SseConnection
{
    /// <summary>连接编号前缀（SseConnection.CONNECTION_ID_PREFIX）。</summary>
    private const string ConnectionIdPrefix = "sse:";

    private readonly SemaphoreSlim _lock = new(1, 1);
    private readonly TaskCompletionSource _done = new(TaskCreationOptions.RunContinuationsAsynchronously);
    private readonly HttpResponse _response;
    private readonly TimeSpan _writeTimeout;
    private long _lastActive;
    private int _failures;
    private int _closed;
    private int _completed;

    public SseConnection(long tenantId, int userType, long userId, string? clientId, DateTime expiresTime, HttpResponse response,
        TimeSpan writeTimeout, long nowMillis)
    {
        Id = ConnectionIdPrefix + IdUtil.FastSimpleUuid();
        TenantId = tenantId;
        UserType = userType;
        UserId = userId;
        ClientId = clientId;
        ExpiresTime = expiresTime;
        _response = response;
        _writeTimeout = writeTimeout;
        _lastActive = nowMillis;
    }

    public string Id { get; }

    public long TenantId { get; }

    public int UserType { get; }

    public long UserId { get; }

    public string? ClientId { get; }

    /// <summary>连接时访问令牌的过期时间（服务时区的墙上时间，与 <see cref="Security.LoginUser.ExpiresTime"/> 相同）。</summary>
    public DateTime ExpiresTime { get; }

    /// <summary>建连时的令牌，凭据复核用（<see cref="Security.PushCredentialRecheckService"/>）；空串时不复核。</summary>
    public string Token { get; init; } = "";

    public long LastActive => Interlocked.Read(ref _lastActive);

    public int Failures => Volatile.Read(ref _failures);

    public bool IsClosed => Volatile.Read(ref _closed) == 1;

    /// <summary>
    /// 等到 SseEmitter#complete（返回 <see cref="SseWaitResult.Completed"/>）、连接超时或请求中止，处理请求的 Action 随之返回。
    /// </summary>
    public async Task<SseWaitResult> WaitAsync(TimeSpan timeout, CancellationToken aborted)
    {
        try
        {
#pragma warning disable VSTHRD003 // _done 是本连接自己的 TaskCompletionSource（续延异步执行），不涉及同步上下文
            await _done.Task.WaitAsync(timeout, aborted).ConfigureAwait(false);
#pragma warning restore VSTHRD003
            return SseWaitResult.Completed;
        }
        catch (TimeoutException)
        {
            return SseWaitResult.TimedOut;
        }
        catch (OperationCanceledException)
        {
            return SseWaitResult.Aborted;
        }
    }

    public string UserKey => BuildUserKey(TenantId, UserType, UserId);

    /// <summary>SseConnection#buildUserKey：租户:用户类型:用户编号。</summary>
    public static string BuildUserKey(long tenantId, int userType, long userId) =>
        string.Join(':', tenantId.ToString(CultureInfo.InvariantCulture), userType.ToString(CultureInfo.InvariantCulture),
            userId.ToString(CultureInfo.InvariantCulture));

    public Task<bool> TryLockAsync(TimeSpan timeout) => _lock.WaitAsync(timeout);

    public Task LockAsync() => _lock.WaitAsync();

    public void Unlock() => _lock.Release();

    /// <summary>
    /// SseConnection#send：已关闭返回失败；等锁超时记一次失败并跳过；写出成功时刷新活跃时间、清零失败次数。
    /// </summary>
    public async Task<SseSendResult> SendAsync(byte[] frame, TimeSpan timeout, long nowMillis)
    {
        if (IsClosed)
        {
            return SseSendResult.Failed;
        }
        if (!await TryLockAsync(timeout).ConfigureAwait(false))
        {
            Interlocked.Increment(ref _failures);
            return SseSendResult.Skipped;
        }
        try
        {
            if (IsClosed || !await WriteAsync(frame).ConfigureAwait(false))
            {
                return SseSendResult.Failed;
            }
            Interlocked.Exchange(ref _lastActive, nowMillis);
            Volatile.Write(ref _failures, 0);
            return SseSendResult.Success;
        }
        finally
        {
            Unlock();
        }
    }

    /// <summary>SseConnection#closeWithLastEvent：拿到锁时先发最后一个事件（失败忽略），之后都结束响应。</summary>
    public async Task CloseWithLastEventAsync(byte[] frame, TimeSpan timeout)
    {
        var locked = await TryLockAsync(timeout).ConfigureAwait(false);
        try
        {
            if (locked)
            {
                await WriteAsync(frame).ConfigureAwait(false);
            }
            Complete();
        }
        finally
        {
            if (locked)
            {
                Unlock();
            }
        }
    }

    /// <summary>调用方持有发送锁。已结束的连接不再写出；写出超时或失败返回 false。</summary>
    public async Task<bool> WriteAsync(byte[] frame)
    {
        if (Volatile.Read(ref _completed) == 1)
        {
            return false;
        }
        try
        {
            using var timeout = new CancellationTokenSource(_writeTimeout);
            await _response.Body.WriteAsync(frame, timeout.Token).ConfigureAwait(false);
            await _response.Body.FlushAsync(timeout.Token).ConfigureAwait(false);
            return true;
        }
        catch (Exception exception) when (exception is IOException or OperationCanceledException or ObjectDisposedException
            or InvalidOperationException)
        {
            return false;
        }
    }

    /// <summary>SseEmitter#complete：通知处理请求的 Action 结束响应。</summary>
    public void Complete()
    {
        if (Interlocked.Exchange(ref _completed, 1) == 0)
        {
            _done.TrySetResult();
        }
    }

    /// <summary>首次标记关闭时返回 true。</summary>
    public bool MarkClosed() => Interlocked.Exchange(ref _closed, 1) == 0;
}

internal enum SseWaitResult
{
    Completed,

    /// <summary>超过连接超时时间（SseEmitter 的 timeout）。</summary>
    TimedOut,

    /// <summary>客户端断开（RequestAborted）。</summary>
    Aborted,
}

internal enum SseSendResult
{
    Success,

    /// <summary>等发送锁超时，本条跳过，计入连续失败次数。</summary>
    Skipped,

    /// <summary>连接已关闭或写出失败，连接不可再用。</summary>
    Failed,
}
