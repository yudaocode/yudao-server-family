using System.Text.Json;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.WebSocket;

/// <summary>
/// WebSocket 发送（LocalWebSocketMessageSender、AbstractWebSocketMessageSender）。tenantId 对应 Java 发送时 TenantContextHolder 的租户：
/// 非 null 时只投递给这个租户的会话，null 时不按租户过滤（系统级广播）。
/// </summary>
public sealed partial class WebSocketMessageSender(
    WebSocketSessionManager manager,
    IOptions<JsonOptions> jsonOptions,
    ILogger<WebSocketMessageSender> logger)
{
    private readonly JsonSerializerOptions _json = jsonOptions.Value.JsonSerializerOptions;

    /// <summary>发给指定用户的全部会话（send(userType, userId, messageType, messageContent)），返回事件编号。</summary>
    public Task<string> SendAsync(long? tenantId, int userType, long userId, string messageType, string? content) =>
        SendAsync(new BusMessage(null, userType, userId, messageType, content, IdUtil.FastSimpleUuid(), tenantId, DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()));

    /// <summary>发给指定用户类型的全部会话（send(userType, messageType, messageContent)）。</summary>
    public Task<string> SendToUserTypeAsync(long? tenantId, int userType, string messageType, string? content) =>
        SendAsync(new BusMessage(null, userType, null, messageType, content, IdUtil.FastSimpleUuid(), tenantId, DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()));

    /// <summary>发给指定会话（send(sessionId, messageType, messageContent)）：会话不属于 tenantId 时不发，避免伪造的会话编号跨租户投递。</summary>
    public Task<string> SendToSessionAsync(long? tenantId, string sessionId, string messageType, string? content) =>
        SendAsync(new BusMessage(sessionId, null, null, messageType, content, IdUtil.FastSimpleUuid(), tenantId, DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()));

    /// <summary>同 <see cref="SendAsync"/>，content 按 JsonUtils#toJsonString 序列化（WebSocketMessageSender#sendObject）。</summary>
    public Task<string> SendObjectAsync(long? tenantId, int userType, long userId, string messageType, object? content) =>
        SendAsync(tenantId, userType, userId, messageType, ToJson(content));

    /// <summary>同 <see cref="SendToUserTypeAsync"/>，content 按 JSON 序列化。</summary>
    public Task<string> SendObjectToUserTypeAsync(long? tenantId, int userType, string messageType, object? content) =>
        SendToUserTypeAsync(tenantId, userType, messageType, ToJson(content));

    internal MessageBus? Bus { get; set; }

    private async Task<string> SendAsync(BusMessage message)
    {
        await (Bus is null ? ReceiveAsync(message) : Bus.SendAsync(message)).ConfigureAwait(false);
        return message.EventId;
    }

    private string ToJson(object? content) => JsonSerializer.Serialize(content, content?.GetType() ?? typeof(object), _json);

    private static List<WebSocketSession> FilterTenant(List<WebSocketSession> sessions, long? tenantId) =>
        tenantId is { } id ? sessions.Where(session => session.TenantId == id).ToList() : sessions;

    /// <summary>
    /// doSend：信封 <c>{"type","content"}</c>（content 是业务对象序列化后的 JSON 文本）序列化一次，逐个会话发送；单个会话失败只记日志
    /// （该连接随之断开），不影响其它会话。
    /// </summary>
    internal async Task ReceiveAsync(BusMessage message)
    {
        var sessions = message switch
        {
            { Target: { Length: > 0 } target } => manager.Get(target) is { } session ? [session] : new List<WebSocketSession>(),
            { UserType: { } type, UserId: { } user } => manager.UserSessions(type, user),
            { UserType: { } type } => manager.TypeSessions(type),
            _ => [],
        };
        sessions = FilterTenant(sessions, message.TenantId);
        var eventId = message.EventId;
        var messageType = message.MessageType;
        var content = message.MessageContent;
        if (sessions.Count == 0)
        {
            LogNoSession(logger, messageType, eventId);
            return;
        }
        var payload = JsonSerializer.Serialize(new WebSocketEnvelope { Type = messageType, Content = content }, _json);
        foreach (var session in sessions)
        {
            if (session.IsClosing)
            {
                LogSessionClosed(logger, session.Id, messageType);
                continue;
            }
            if (!await session.SendTextAsync(payload).ConfigureAwait(false))
            {
                LogSendFailed(logger, session.Id, messageType);
                continue;
            }
            LogSent(logger, session.Id, messageType, eventId);
        }
    }

    [LoggerMessage(Level = LogLevel.Debug, Message = "WebSocket 消息未匹配到会话 messageType={MessageType} eventId={EventId}")]
    private static partial void LogNoSession(ILogger logger, string? messageType, string eventId);

    [LoggerMessage(Level = LogLevel.Error, Message = "WebSocket 会话已关闭 session={Session} messageType={MessageType}")]
    private static partial void LogSessionClosed(ILogger logger, string session, string? messageType);

    [LoggerMessage(Level = LogLevel.Error, Message = "WebSocket 消息发送失败 session={Session} messageType={MessageType}")]
    private static partial void LogSendFailed(ILogger logger, string session, string? messageType);

    [LoggerMessage(Level = LogLevel.Debug, Message = "WebSocket 消息发送成功 session={Session} messageType={MessageType} eventId={EventId}")]
    private static partial void LogSent(ILogger logger, string session, string? messageType, string eventId);
}

/// <summary>
/// JsonWebSocketMessage：收发共用的信封，content 是业务消息的 JSON 文本。
/// </summary>
public sealed class WebSocketEnvelope
{
    public string? Type { get; set; }

    public string? Content { get; set; }
}
