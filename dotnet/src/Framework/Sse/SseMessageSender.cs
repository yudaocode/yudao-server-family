using Yudao.Framework.WebSocket;
using System.Text.Json;
using Microsoft.Extensions.Logging;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;

namespace Yudao.Framework.Sse;

/// <summary>
/// SSE 发送（LocalSseMessageSender、SseMessageSender）。tenantId 对应 Java 发送时 TenantContextHolder 的租户：非 null 时只投递给
/// 这个租户的连接，null 时不按租户过滤。只在 yudao.sse.enable=true 时注册。
/// </summary>
public sealed partial class SseMessageSender
{
    private readonly SseSessionManager _manager;
    private readonly SseOptions _options;
    private readonly AppClock _clock;
    private readonly ILogger<SseMessageSender> _logger;

    internal SseMessageSender(SseSessionManager manager, SseOptions options, AppClock clock, ILogger<SseMessageSender> logger)
    {
        _manager = manager;
        _options = options;
        _clock = clock;
        _logger = logger;
    }

    /// <summary>
    /// send(connectionId, userType, userId, messageType, messageContent)：connectionId 非空时只发这条连接；否则 userType、userId 都有时
    /// 发给该用户，只有 userType 时发给该类型的全部用户；返回事件编号。
    /// </summary>
    public async Task<string> SendAsync(long? tenantId, string? connectionId, int? userType, long? userId, string messageType, string? content)
    {
        var message = new SseMessage(string.IsNullOrEmpty(connectionId) ? null : connectionId, userType, userId, messageType, content,
            IdUtil.FastSimpleUuid(), tenantId, _clock.NowMillis());
        if (Bus is null)
        {
            await DeliverAsync(message).ConfigureAwait(false);
        }
        else
        {
            await Bus.SendAsync(new BusMessage(message.ConnectionId, userType, userId, messageType, content, message.EventId, tenantId, message.Timestamp)).ConfigureAwait(false);
        }
        return message.EventId;
    }

    /// <summary>sendObject(userType, messageType, messageContent)：content 按 JsonUtils#toJsonString 序列化，发给该类型的全部用户。</summary>
    public Task<string> SendObjectToUserTypeAsync(long? tenantId, int userType, string messageType, object? content) =>
        SendAsync(tenantId, null, userType, null, messageType,
            JsonSerializer.Serialize(content, content?.GetType() ?? typeof(object), _manager.Json));

    internal MessageBus? Bus { get; set; }

    internal Task ReceiveAsync(BusMessage message) =>
        DeliverAsync(new SseMessage(string.IsNullOrEmpty(message.Target) ? null : message.Target, message.UserType, message.UserId,
            message.MessageType, message.MessageContent, message.EventId, message.TenantId, message.Timestamp));

    private async Task DeliverAsync(SseMessage message)
    {
        var connections = ConnectionsOf(message);
        if (connections.Count == 0)
        {
            LogNoConnection(_logger, message.ConnectionId, message.TenantId, message.UserType, message.UserId, message.MessageType);
            return;
        }
        var frame = SseEventEncoder.EncodeMessage(message, _manager.Json);
        foreach (var connection in connections)
        {
            await SendToAsync(connection, frame, message).ConfigureAwait(false);
        }
    }

    /// <summary>SseMessageSender#doSend：写出失败直接移除连接；等锁超时跳过，连续失败达到上限时移除。</summary>
    private async Task SendToAsync(SseConnection connection, byte[] frame, SseMessage message)
    {
        switch (await connection.SendAsync(frame, _options.SendTimeout, _clock.NowMillis()).ConfigureAwait(false))
        {
            case SseSendResult.Success:
                LogSent(_logger, connection.Id, message.EventId, message.MessageType);
                break;
            case SseSendResult.Failed:
                LogSendFailed(_logger, connection.Id, message.EventId);
                _manager.Abort(connection);
                break;
            default:
                var failures = connection.Failures;
                LogLockTimeout(_logger, connection.Id, message.EventId, failures);
                if (failures >= _options.MaxSendFailures)
                {
                    _manager.Abort(connection);
                }
                break;
        }
    }

    /// <summary>SseMessageSender#getConnectionList：指定连接时连接不属于消息租户则不投递。</summary>
    private List<SseConnection> ConnectionsOf(SseMessage message)
    {
        if (message.ConnectionId is { } connectionId)
        {
            if (_manager.Get(connectionId) is not { } connection)
            {
                return [];
            }
            if (message.TenantId is { } tenantId && tenantId != connection.TenantId)
            {
                LogTenantMismatch(_logger, connection.Id, connection.TenantId, tenantId);
                return [];
            }
            return [connection];
        }
        return message switch
        {
            { UserType: { } type, UserId: { } user } => _manager.UserConnections(message.TenantId, type, user),
            { UserType: { } type } => _manager.TypeConnections(message.TenantId, type),
            _ => [],
        };
    }

    [LoggerMessage(Level = LogLevel.Debug,
        Message = "SSE 消息未匹配到连接 connection={Connection} tenantId={TenantId} userType={UserType} userId={UserId} messageType={MessageType}")]
    private static partial void LogNoConnection(ILogger logger, string? connection, long? tenantId, int? userType, long? userId, string? messageType);

    [LoggerMessage(Level = LogLevel.Information, Message = "SSE 发送消息成功 connection={Connection} eventId={EventId} messageType={MessageType}")]
    private static partial void LogSent(ILogger logger, string connection, string eventId, string? messageType);

    [LoggerMessage(Level = LogLevel.Warning, Message = "SSE 发送消息失败，移除连接 connection={Connection} eventId={EventId}")]
    private static partial void LogSendFailed(ILogger logger, string connection, string eventId);

    [LoggerMessage(Level = LogLevel.Warning, Message = "SSE 等待发送锁超时，跳过消息 connection={Connection} eventId={EventId} failures={Failures}")]
    private static partial void LogLockTimeout(ILogger logger, string connection, string eventId, int failures);

    [LoggerMessage(Level = LogLevel.Warning,
        Message = "SSE 连接租户与消息租户不匹配，忽略投递 connection={Connection} tenantId={TenantId} messageTenantId={MessageTenantId}")]
    private static partial void LogTenantMismatch(ILogger logger, string connection, long tenantId, long messageTenantId);
}
