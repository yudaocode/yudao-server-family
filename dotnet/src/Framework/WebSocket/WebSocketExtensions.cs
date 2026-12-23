using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.ApplicationModels;
using Microsoft.Extensions.DependencyInjection;
using Yudao.Framework.Security;

namespace Yudao.Framework.WebSocket;

/// <summary>
/// WebSocket 的装配（YudaoWebSocketAutoConfiguration）：由 yudao.websocket.enable 控制，默认开启，发送器默认为进程内的 local。
/// 推送连接（WebSocket 与开启时的 SSE）的凭据复核一并登记（<see cref="PushCredentialRecheckService"/>）。
/// </summary>
public static class WebSocketExtensions
{
    public static IServiceCollection AddYudaoWebSocket(this IServiceCollection services, PushRecheckOptions? recheck = null, bool enable = true)
    {
        if (!enable)
        {
            services.Configure<MvcOptions>(options => options.Conventions.Add(new DisableWebSocket()));
        }
        services.AddSingleton(new WebSocketProperties(enable));
        services.AddSingleton<WebSocketSessionManager>();
        services.AddSingleton<WebSocketMessageSender>();
        services.AddSingleton<WebSocketHandler>();
        services.AddSingleton(recheck ?? new PushRecheckOptions());
        services.AddHostedService<PushCredentialRecheckService>();
        return services;
    }

    private sealed class DisableWebSocket : IApplicationModelConvention
    {
        public void Apply(ApplicationModel application)
        {
            foreach (var controller in application.Controllers.Where(c => c.Attributes.OfType<WebSocketEnabledOnlyAttribute>().Any()).ToList())
            {
                application.Controllers.Remove(controller);
            }
        }
    }
}

/// <summary>yudao.websocket.enable；Java 关闭时没有 WebSocketProperties 这个 Bean。</summary>
public sealed record WebSocketProperties(bool Enable);

[AttributeUsage(AttributeTargets.Class)]
public sealed class WebSocketEnabledOnlyAttribute : Attribute;
