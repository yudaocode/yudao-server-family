using Microsoft.Extensions.DependencyInjection;

namespace Yudao.Framework.WebSocket;

/// <summary>
/// WebSocket 的装配（YudaoWebSocketAutoConfiguration）：始终开启（yudao.websocket.enable 默认 true），发送器为进程内的 local。
/// </summary>
public static class WebSocketExtensions
{
    public static IServiceCollection AddYudaoWebSocket(this IServiceCollection services)
    {
        services.AddSingleton<WebSocketSessionManager>();
        services.AddSingleton<WebSocketMessageSender>();
        services.AddSingleton<WebSocketHandler>();
        return services;
    }
}
