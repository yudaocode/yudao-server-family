using Yudao.Framework.WebSocket;

namespace Yudao.Module.Infra.Api;

/// <summary>
/// WebSocketSenderApi：供其它模块向 WebSocket 会话推送。tenantId 是 Java 发送时 TenantContextHolder 的租户：非 null 时只投递给该租户的会话。
/// </summary>
public interface IWebSocketSenderApi
{
    /// <summary>sendObject(userType, messageType, messageContent)：发给该类型的全部用户，content 按 JSON 序列化；返回事件编号。</summary>
    Task<string> SendObjectAsync(long? tenantId, int userType, string messageType, object? content);

    /// <summary>sendObject(userType, userId, messageType, messageContent)。</summary>
    Task<string> SendObjectAsync(long? tenantId, int userType, long userId, string messageType, object? content);
}

internal sealed class WebSocketSenderApi(WebSocketMessageSender sender) : IWebSocketSenderApi
{
    public Task<string> SendObjectAsync(long? tenantId, int userType, string messageType, object? content) =>
        sender.SendObjectToUserTypeAsync(tenantId, userType, messageType, content);

    public Task<string> SendObjectAsync(long? tenantId, int userType, long userId, string messageType, object? content) =>
        sender.SendObjectAsync(tenantId, userType, userId, messageType, content);
}
