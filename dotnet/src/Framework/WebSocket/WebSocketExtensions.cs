using Microsoft.Extensions.DependencyInjection;
using Yudao.Framework.Security;

namespace Yudao.Framework.WebSocket;

/// <summary>
/// WebSocket 的装配（YudaoWebSocketAutoConfiguration）：始终开启（yudao.websocket.enable 默认 true），发送器为进程内的 local。
/// 推送连接（WebSocket 与开启时的 SSE）的凭据复核一并登记（<see cref="PushCredentialRecheckService"/>）。
/// </summary>
public static class WebSocketExtensions
{
    public static IServiceCollection AddYudaoWebSocket(this IServiceCollection services, PushRecheckOptions? recheck = null)
    {
        services.AddSingleton<WebSocketSessionManager>();
        services.AddSingleton<WebSocketMessageSender>();
        services.AddSingleton<WebSocketHandler>();
        services.AddSingleton(recheck ?? new PushRecheckOptions());
        services.AddHostedService<PushCredentialRecheckService>();
        return services;
    }
}
