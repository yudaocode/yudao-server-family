using Microsoft.Extensions.DependencyInjection;
using Yudao.Framework.Push.Sse;
using Yudao.Framework.Push.WebSocket;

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

/// <summary>
/// SseSenderApi：供其它模块向 SSE 连接推送。yudao.sse.enable=false 时什么也不做、返回 null（Java 的 SseSenderApi 实现此时不注册，
/// 业务按可选依赖跳过）。
/// </summary>
public interface ISseSenderApi
{
    /// <summary>sendObject(userType, messageType, messageContent)：发给该类型的全部用户，content 按 JSON 序列化；返回事件编号。</summary>
    Task<string?> SendObjectAsync(long? tenantId, int userType, string messageType, object? content);
}

internal sealed class WebSocketSenderApi(WebSocketMessageSender sender) : IWebSocketSenderApi
{
    public Task<string> SendObjectAsync(long? tenantId, int userType, string messageType, object? content) =>
        sender.SendObjectToUserTypeAsync(tenantId, userType, messageType, content);

    public Task<string> SendObjectAsync(long? tenantId, int userType, long userId, string messageType, object? content) =>
        sender.SendObjectAsync(tenantId, userType, userId, messageType, content);
}

internal sealed class SseSenderApi(IServiceProvider provider) : ISseSenderApi
{
    private readonly SseMessageSender? _sender = provider.GetService<SseMessageSender>();

    public async Task<string?> SendObjectAsync(long? tenantId, int userType, string messageType, object? content) =>
        _sender is null ? null : await _sender.SendObjectToUserTypeAsync(tenantId, userType, messageType, content).ConfigureAwait(false);
}
