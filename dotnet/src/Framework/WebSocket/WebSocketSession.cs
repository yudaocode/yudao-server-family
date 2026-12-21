using System.Net.WebSockets;
using System.Text;
using Yudao.Framework.Security;

namespace Yudao.Framework.WebSocket;

/// <summary>
/// 一个已建立的 WebSocket 连接（Java WebSocketSession，属性里的登录用户与 clientId）。同一会话的写出串行（Java 用
/// ConcurrentWebSocketSessionDecorator 保证发送不并发）；单次写出超过 5 秒或失败时连接已不可靠，直接断开，读循环随之结束并移除会话。
/// </summary>
public sealed class WebSocketSession : IDisposable
{
    /// <summary>单次发送的时间上限（ConcurrentWebSocketSessionDecorator 的 sendTimeLimit 5 秒）。</summary>
    internal static readonly TimeSpan SendTimeLimit = TimeSpan.FromSeconds(5);

    /// <summary>发出关闭帧后等待对端回关闭帧的时间，超时直接断开。</summary>
    internal static readonly TimeSpan CloseWait = TimeSpan.FromSeconds(5);

    private readonly System.Net.WebSockets.WebSocket _socket;
    private readonly SemaphoreSlim _writeLock = new(1, 1);
    private readonly CancellationTokenSource _readAbort = new();
    private int _closing;

    internal WebSocketSession(string id, System.Net.WebSockets.WebSocket socket, LoginUser user, string? clientId, string token)
    {
        Id = id;
        _socket = socket;
        User = user;
        ClientId = clientId;
        Token = token;
    }

    /// <summary>建连时的令牌（访问令牌或刷新令牌），凭据复核用（<see cref="Security.PushCredentialRecheckService"/>）。</summary>
    internal string Token { get; }

    /// <summary>会话编号。</summary>
    public string Id { get; }

    /// <summary>登录用户编号（WebSocketFrameworkUtils#getLoginUserId）。</summary>
    public long UserId => User.Id;

    /// <summary>登录用户类型。</summary>
    public int UserType => User.UserType;

    /// <summary>登录用户的租户（WebSocketFrameworkUtils#getTenantId）。</summary>
    public long TenantId => User.TenantId;

    internal LoginUser User { get; }

    internal string? ClientId { get; }

    internal System.Net.WebSockets.WebSocket Socket => _socket;

    /// <summary>读循环用的取消信号：发出关闭帧后 <see cref="CloseWait"/> 内对端没有回关闭帧时取消（ManagedWebSocket 随之断开）。</summary>
    internal CancellationToken ReadAbort => _readAbort.Token;

    /// <summary>已发出关闭帧（Java 的会话已关闭，isOpen 为 false）：之后收到的消息不再处理，发送跳过。</summary>
    internal bool IsClosing => Volatile.Read(ref _closing) == 1;

    /// <summary>发送文本帧；失败或超时时断开连接并返回 false。</summary>
    internal async Task<bool> SendTextAsync(string text)
    {
        var bytes = Encoding.UTF8.GetBytes(text);
        await _writeLock.WaitAsync().ConfigureAwait(false);
        try
        {
            using var timeout = new CancellationTokenSource(SendTimeLimit);
            await _socket.SendAsync(bytes, WebSocketMessageType.Text, endOfMessage: true, timeout.Token).ConfigureAwait(false);
            return true;
        }
        catch (Exception exception) when (exception is WebSocketException or OperationCanceledException or ObjectDisposedException
            or InvalidOperationException or IOException)
        {
            _socket.Abort();
            return false;
        }
        finally
        {
            _writeLock.Release();
        }
    }

    /// <summary>
    /// 发出关闭帧（WebSocketSession#close(CloseStatus)），只发一次。对端回关闭帧后由读循环结束；不回时 <see cref="CloseWait"/> 后断开。
    /// </summary>
    internal async Task CloseAsync(int code, string reason)
    {
        if (Interlocked.Exchange(ref _closing, 1) == 1)
        {
            return;
        }
        await _writeLock.WaitAsync().ConfigureAwait(false);
        try
        {
            if (_socket.State is WebSocketState.Open or WebSocketState.CloseReceived)
            {
                using var timeout = new CancellationTokenSource(SendTimeLimit);
                await _socket.CloseOutputAsync((WebSocketCloseStatus)code, reason, timeout.Token).ConfigureAwait(false);
            }
        }
        catch (Exception exception) when (exception is WebSocketException or OperationCanceledException or ObjectDisposedException
            or InvalidOperationException or IOException)
        {
            _socket.Abort();
            return;
        }
        finally
        {
            _writeLock.Release();
        }
        try
        {
            _readAbort.CancelAfter(CloseWait);
        }
        catch (ObjectDisposedException)
        {
            // 读循环已结束、会话已释放
        }
    }

    /// <summary>
    /// 读循环结束后释放读取的取消信号（CancelAfter 的计时器）。发送锁不释放：发送方可能仍持有会话快照，SemaphoreSlim 没有取用
    /// AvailableWaitHandle 时不占非托管资源。
    /// </summary>
    public void Dispose() => _readAbort.Dispose();
}
