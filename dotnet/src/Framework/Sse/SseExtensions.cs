using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.ApplicationModels;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;
using Yudao.Framework.Common.Util.Time;

namespace Yudao.Framework.Sse;

/// <summary>
/// 标记只在 yudao.sse.enable=true 时存在的 Controller（Java 的 @ConditionalOnProperty）：关闭时从 MVC 里移除，这些路由按不存在处理。
/// </summary>
[AttributeUsage(AttributeTargets.Class)]
public sealed class SseEnabledOnlyAttribute : Attribute;

/// <summary>
/// SSE 的装配（YudaoSseAutoConfiguration）：由 yudao.sse.enable 控制，关闭时不注册连接、发送与心跳。
/// </summary>
public static class SseExtensions
{
    public static IServiceCollection AddYudaoSse(this IServiceCollection services, SseOptions sseOptions)
    {
        ArgumentNullException.ThrowIfNull(sseOptions);
        services.AddSingleton(sseOptions);
        services.Configure<MvcOptions>(options => options.Conventions.Add(new SseControllerConvention(sseOptions.Enable)));
        if (!sseOptions.Enable)
        {
            return services;
        }
        services.AddSingleton(provider => new SseSessionManager(sseOptions, provider.GetRequiredService<IOptions<JsonOptions>>(),
            provider.GetRequiredService<ILogger<SseSessionManager>>()));
        services.AddSingleton(provider => new SseMessageSender(provider.GetRequiredService<SseSessionManager>(), sseOptions,
            provider.GetRequiredService<AppClock>(), provider.GetRequiredService<ILogger<SseMessageSender>>()));
        services.AddSingleton(provider => new SseEndpointHandler(provider.GetRequiredService<SseSessionManager>(), sseOptions,
            provider.GetRequiredService<AppClock>(), provider.GetRequiredService<ILogger<SseEndpointHandler>>()));
        services.AddHostedService(provider => new SseHeartbeatService(provider.GetRequiredService<SseSessionManager>(), sseOptions,
            provider.GetRequiredService<AppClock>(), provider.GetRequiredService<IHostApplicationLifetime>(),
            provider.GetRequiredService<ILogger<SseHeartbeatService>>()));
        return services;
    }

    /// <summary>SSE 关闭时移除带 <see cref="SseEnabledOnlyAttribute"/> 的 Controller。</summary>
    private sealed class SseControllerConvention(bool enabled) : IApplicationModelConvention
    {
        public void Apply(ApplicationModel application)
        {
            if (enabled)
            {
                return;
            }
            var removed = application.Controllers
                .Where(controller => controller.Attributes.OfType<SseEnabledOnlyAttribute>().Any())
                .ToList();
            foreach (var controller in removed)
            {
                application.Controllers.Remove(controller);
            }
        }
    }
}
