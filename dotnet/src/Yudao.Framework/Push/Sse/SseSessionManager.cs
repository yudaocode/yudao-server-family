using System.Text.Json;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;

namespace Yudao.Framework.Push.Sse;

/// <summary>
/// 连接登记（SseEmitterSessionManager）：按连接编号与用户键索引，同一用户同一 clientId 的新连接顶替旧连接。
/// </summary>
internal sealed partial class SseSessionManager(SseOptions options, IOptions<JsonOptions> jsonOptions, ILogger<SseSessionManager> logger)
{
    private readonly Lock _lock = new();
    private readonly Dictionary<string, SseConnection> _connections = new(StringComparer.Ordinal);

    /// <summary>用户键到连接（按登记顺序，CopyOnWriteArraySet）。</summary>
    private readonly Dictionary<string, List<SseConnection>> _users = new(StringComparer.Ordinal);

    private int _shutdown;

    internal JsonSerializerOptions Json { get; } = jsonOptions.Value.JsonSerializerOptions;

    public bool IsShutdown => Volatile.Read(ref _shutdown) == 1;

    /// <summary>停机中或连接已关闭时返回 false；被顶替的旧连接先移出索引，再发 close REPLACED。</summary>
    public async Task<bool> RegisterAsync(SseConnection connection)
    {
        if (IsShutdown)
        {
            return false;
        }
        SseConnection? replaced = null;
        lock (_lock)
        {
            if (connection.IsClosed)
            {
                return false;
            }
            if (connection.ClientId is not null && _users.TryGetValue(connection.UserKey, out var list))
            {
                replaced = list.FirstOrDefault(existing => existing.ClientId == connection.ClientId);
            }
            if (replaced is not null)
            {
                RemoveIndex(replaced);
            }
            _connections[connection.Id] = connection;
            if (!_users.TryGetValue(connection.UserKey, out var users))
            {
                _users[connection.UserKey] = users = [];
            }
            users.Add(connection);
        }
        if (replaced is not null)
        {
            await CloseAsync(replaced, SseCloseReason.Replaced).ConfigureAwait(false);
        }
        if (IsShutdown)
        {
            Remove(connection);
            return false;
        }
        return true;
    }

    public void Remove(SseConnection connection)
    {
        lock (_lock)
        {
            RemoveIndex(connection);
        }
    }

    /// <summary>调用方持有锁；只移除同一个连接对象（ConcurrentMap#remove(key, value)）。</summary>
    private void RemoveIndex(SseConnection connection)
    {
        if (_connections.TryGetValue(connection.Id, out var existing) && ReferenceEquals(existing, connection))
        {
            _connections.Remove(connection.Id);
        }
        if (_users.TryGetValue(connection.UserKey, out var list))
        {
            list.RemoveAll(item => ReferenceEquals(item, connection));
            if (list.Count == 0)
            {
                _users.Remove(connection.UserKey);
            }
        }
    }

    /// <summary>首次关闭时发送 close 事件并结束响应；已关闭的只移出索引。</summary>
    public async Task CloseAsync(SseConnection connection, SseCloseReason reason)
    {
        if (!connection.MarkClosed())
        {
            Remove(connection);
            return;
        }
        await connection.CloseWithLastEventAsync(SseEventEncoder.EncodeClose(reason, Json), options.SendTimeout).ConfigureAwait(false);
        Remove(connection);
        LogClosed(logger, connection.Id, connection.UserKey, reason.Name);
    }

    /// <summary>不发 close 事件，直接结束响应并移出索引（发送失败、连接超时、僵尸连接）。</summary>
    public void Abort(SseConnection connection)
    {
        if (connection.MarkClosed())
        {
            connection.Complete();
        }
        Remove(connection);
    }

    /// <summary>拒绝新连接，向全部连接发 close SHUTDOWN。</summary>
    public async Task ShutdownAsync()
    {
        Volatile.Write(ref _shutdown, 1);
        var list = All();
        await Task.WhenAll(list.Select(connection => CloseAsync(connection, SseCloseReason.Shutdown))).ConfigureAwait(false);
        if (list.Count > 0)
        {
            LogShutdown(logger, list.Count);
        }
    }

    public SseConnection? Get(string id)
    {
        lock (_lock)
        {
            return _connections.GetValueOrDefault(id);
        }
    }

    public List<SseConnection> All()
    {
        lock (_lock)
        {
            return [.. _connections.Values];
        }
    }

    /// <summary>getConnectionList(tenantId, userType, userId)：有租户时按用户键取，否则在全部连接里按类型与用户过滤。</summary>
    public List<SseConnection> UserConnections(long? tenantId, int userType, long userId)
    {
        if (tenantId is { } id)
        {
            lock (_lock)
            {
                return _users.TryGetValue(SseConnection.BuildUserKey(id, userType, userId), out var list) ? [.. list] : [];
            }
        }
        return Filter(null, userType, userId);
    }

    /// <summary>getConnectionList(tenantId, userType)：租户为 null 时不按租户过滤。</summary>
    public List<SseConnection> TypeConnections(long? tenantId, int userType) => Filter(tenantId, userType, null);

    private List<SseConnection> Filter(long? tenantId, int userType, long? userId) =>
        All().Where(connection => (tenantId is null || tenantId == connection.TenantId) && userType == connection.UserType
            && (userId is null || userId == connection.UserId)).ToList();

    [LoggerMessage(Level = LogLevel.Information, Message = "SSE 连接已关闭 connection={Connection} user={User} reason={Reason}")]
    private static partial void LogClosed(ILogger logger, string connection, string user, string reason);

    [LoggerMessage(Level = LogLevel.Information, Message = "已关闭 SSE 连接 count={Count}")]
    private static partial void LogShutdown(ILogger logger, int count);
}
