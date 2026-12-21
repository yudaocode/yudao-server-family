using Microsoft.AspNetCore.Authentication;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Http.Features;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Security;
using Yudao.Framework.Web.Exceptions;
using Yudao.Framework.Web.Json;
using Yudao.Framework.Web.Multipart;
using Yudao.Framework.WebSocket;

namespace Yudao.Framework.Web;

/// <summary>
/// Framework/Web 的装配：Controllers、请求体解析、校验响应、权限过滤器、令牌认证与中间件管道。
/// </summary>
public static class YudaoWebExtensions
{
    /// <summary>multipart 每个部分的上限（spring.servlet.multipart.max-file-size = 16MB）。</summary>
    public const long MultipartPartLimit = 16L * 1024 * 1024;

    public static IMvcBuilder AddYudaoWeb(this IServiceCollection services, AppClock clock)
    {
        services.AddSingleton(clock);
        // spring.servlet.multipart.max-file-size：每个部分 16 MiB（整个请求 32 MiB 由 Kestrel 的请求体上限控制）
        services.Configure<FormOptions>(options => options.MultipartBodyLengthLimit = MultipartPartLimit);
        services.AddAuthentication(TokenAuthenticationHandler.SchemeName)
            .AddScheme<AuthenticationSchemeOptions, TokenAuthenticationHandler>(TokenAuthenticationHandler.SchemeName, null);
        return services.AddControllers(options =>
            {
                options.InputFormatters.Clear();
                options.InputFormatters.Add(new JsonInputFormatter(clock));
                options.Filters.Add<MultipartBindingFilter>();
                options.Filters.Add<PermissionFilter>();
                options.Filters.Add<ApiLogResultFilter>();
                options.Conventions.Add(new HeadForGetConvention());
                // 可空性不代表 Java 的 @NotNull：只认显式的校验特性
                options.SuppressImplicitRequiredAttributeForNonNullableReferenceTypes = true;
                options.SuppressAsyncSuffixInActionNames = false;
            })
            .ConfigureApiBehaviorOptions(options =>
            {
                options.InvalidModelStateResponseFactory = ModelStateResponses.Create;
                options.SuppressMapClientErrors = true;
            })
            .AddJsonOptions(options => JsonWire.Configure(options.JsonSerializerOptions, clock));
    }

    /// <summary>
    /// API 访问日志与错误日志：注册异步写入的分发器（写入方 <see cref="IApiLogWriter"/> 由 Infra 模块提供）。
    /// </summary>
    /// <param name="services">服务集合。</param>
    /// <param name="accessLogEnable">yudao.access-log.enable；错误日志没有开关。</param>
    public static IServiceCollection AddYudaoApiLog(this IServiceCollection services, bool accessLogEnable)
    {
        services.AddSingleton(provider => new ApiLogDispatcher(provider.GetRequiredService<IApiLogWriter>(),
            provider.GetRequiredService<ILogger<ApiLogDispatcher>>())
        { AccessLogEnable = accessLogEnable });
        services.AddHostedService(provider => provider.GetRequiredService<ApiLogDispatcher>());
        return services;
    }

    /// <summary>
    /// 中间件顺序：Connection: close 的整包写出 → CORS → 请求 URI 防火墙 → API 访问日志 → 异常 → WebSocket 升级 → 路由 → 令牌认证 → 登录与租户守卫 → Controllers（模型校验 → 权限码 → Action）。
    /// WebSocket 不主动发 ping（Tomcat 默认不发）；握手校验与消息处理在 <c>/infra/ws</c> 的 Controller 里，升级前换上补无效 UTF-8 关闭原因的升级流。
    /// </summary>
    public static void UseYudaoWeb(this WebApplication app)
    {
        app.UseMiddleware<ConnectionCloseMiddleware>();
        app.UseMiddleware<CorsMiddleware>();
        app.UseMiddleware<RequestFirewallMiddleware>();
        app.UseMiddleware<ApiLogMiddleware>();
        app.UseMiddleware<ExceptionMiddleware>();
        app.UseMiddleware<InvalidUtf8CloseReasonMiddleware>();
        app.UseWebSockets(new WebSocketOptions { KeepAliveInterval = TimeSpan.Zero });
        app.UseRouting();
        app.UseAuthentication();
        app.UseMiddleware<SecurityGuardMiddleware>();
        app.MapControllers();
    }
}
