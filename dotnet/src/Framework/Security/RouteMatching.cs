using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Routing;
using Yudao.Framework.Common.Enums;

namespace Yudao.Framework.Security;

/// <summary>
/// 让安全判定与实际命中的端点一致。ASP.NET Core 路由不区分大小写、容忍结尾多一个 <c>/</c>，Spring MVC（Java 基线）区分大小写、
/// 不匹配多余的结尾斜杠：只按路由匹配的话，<c>/ADMIN-API/...</c> 会进到管理端接口，而按请求路径做的用户类型、
/// 忽略租户判定却认不出它。这里统一用 <see cref="AntPath"/> 把请求路径与端点的路由模板按 Java 规则再比一次：
/// 比不上的视为没有匹配到（之后按未匹配的路由返回 401 / 404），比得上的才由端点决定所需的用户类型。
/// </summary>
internal static partial class RouteMatching
{
    public const string MethodNotAllowedDisplayName = "405 HTTP Method Not Supported";

    /// <summary>
    /// 端点的路由模板，带前导 <c>/</c>，如 <c>/admin-api/system/auth/login</c>。ASP.NET 的 catch-all 参数（<c>{**path}</c>）写成 Spring 的
    /// <c>**</c>，与 Java 路由表的键一致。
    /// </summary>
    public static string Pattern(RouteEndpoint endpoint) =>
        CatchAll().Replace("/" + (endpoint.RoutePattern.RawText ?? "").TrimStart('/'), "**");

    [System.Text.RegularExpressions.GeneratedRegex(@"\{\*\*?[^}]*\}")]
    private static partial System.Text.RegularExpressions.Regex CatchAll();

    public static bool IsMethodNotAllowed(Endpoint endpoint) => endpoint.DisplayName == MethodNotAllowedDisplayName;

    /// <summary>
    /// 本次请求按 Java 规则命中的业务端点；没有命中、只是忽略大小写或结尾斜杠才命中、或者是 405 占位端点时返回 null。
    /// </summary>
    public static RouteEndpoint? ExactEndpoint(HttpContext context) =>
        context.GetEndpoint() is RouteEndpoint endpoint && !IsMethodNotAllowed(endpoint)
            && AntPath.Match(Pattern(endpoint), context.Request.Path.Value ?? "")
            ? endpoint
            : null;

    /// <summary>
    /// 是否有业务端点按 Java 规则匹配该路径（不看 HTTP 方法），用来区分 405 与 404。
    /// </summary>
    public static bool AnyExact(EndpointDataSource endpoints, string path) =>
        endpoints.Endpoints.OfType<RouteEndpoint>()
            .Any(endpoint => !IsMethodNotAllowed(endpoint) && AntPath.Match(Pattern(endpoint), path));

    /// <summary>
    /// WebFrameworkUtils#getLoginUserType：<c>/admin-api</c> 为管理员、<c>/app-api</c> 为会员，其它不比对。
    /// 命中业务端点时由端点的路由模板决定；没有命中时与 Java 一样按请求路径（区分大小写）判断。
    /// </summary>
    public static int? ExpectedUserType(HttpContext context)
    {
        var path = ExactEndpoint(context) is { } endpoint ? Pattern(endpoint) : context.Request.Path.Value ?? "";
        if (path.StartsWith("/admin-api", StringComparison.Ordinal))
        {
            return UserType.Admin;
        }
        if (path.StartsWith("/app-api", StringComparison.Ordinal))
        {
            return UserType.Member;
        }
        return null;
    }
}
