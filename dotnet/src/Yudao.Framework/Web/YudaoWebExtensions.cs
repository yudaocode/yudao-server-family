using Microsoft.AspNetCore.Authentication;
using Microsoft.AspNetCore.Builder;
using Microsoft.Extensions.DependencyInjection;
using Yudao.Framework.Security;
using Yudao.Framework.Time;
using Yudao.Framework.Web.Json;

namespace Yudao.Framework.Web;

/// <summary>
/// Framework/Web 的装配：Controllers、请求体解析、校验响应、权限过滤器、令牌认证与中间件管道。
/// </summary>
public static class YudaoWebExtensions
{
    public static IMvcBuilder AddYudaoWeb(this IServiceCollection services, AppClock clock)
    {
        services.AddSingleton(clock);
        services.AddAuthentication(TokenAuthenticationHandler.SchemeName)
            .AddScheme<AuthenticationSchemeOptions, TokenAuthenticationHandler>(TokenAuthenticationHandler.SchemeName, null);
        return services.AddControllers(options =>
            {
                options.InputFormatters.Clear();
                options.InputFormatters.Add(new JavaJsonInputFormatter());
                options.Filters.Add<PermissionFilter>();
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
    /// 中间件顺序：异常 → 路由 → 令牌认证 → 登录与租户守卫 → Controllers（模型校验 → 权限码 → Action）。
    /// </summary>
    public static void UseYudaoWeb(this WebApplication app)
    {
        app.UseMiddleware<CorsMiddleware>();
        app.UseMiddleware<ExceptionMiddleware>();
        app.UseRouting();
        app.UseAuthentication();
        app.UseMiddleware<SecurityGuardMiddleware>();
        app.MapControllers();
    }
}
