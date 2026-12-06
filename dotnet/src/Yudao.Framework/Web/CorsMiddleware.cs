using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Primitives;

namespace Yudao.Framework.Web;

/// <summary>
/// 对应 Java <c>YudaoWebAutoConfiguration#corsFilterBean</c>（Spring CorsFilter + DefaultCorsProcessor，过滤器链最前）：
/// 允许任意来源模式、任意请求头与方法，携带凭据，不设置 Max-Age，不暴露额外响应头。
/// <list type="bullet">
/// <item>没有 Origin，或 Origin 与本次请求的协议、主机、端口相同（Spring CorsUtils#isCorsRequest）时不处理。</item>
/// <item>预检（OPTIONS 且带 Access-Control-Request-Method）直接返回 HTTP 200 空响应体，不经过认证与租户校验；
/// ASP.NET Core 自带的 CORS 中间件对预检返回 204，所以不用它。</item>
/// <item>多个请求头按 Spring 6.2 的 HttpHeaders#toCommaDelimitedString 用「,」连接。</item>
/// </list>
/// </summary>
internal sealed class CorsMiddleware(RequestDelegate next)
{
    public Task InvokeAsync(HttpContext context)
    {
        var origin = context.Request.Headers.Origin.ToString();
        if (origin.Length == 0 || IsSameOrigin(context.Request, origin))
        {
            return next(context);
        }
        var headers = context.Response.Headers;
        headers.Append("Vary", "Origin");
        headers.Append("Vary", "Access-Control-Request-Method");
        headers.Append("Vary", "Access-Control-Request-Headers");
        var requestMethod = context.Request.Headers.AccessControlRequestMethod.ToString();
        var preflight = HttpMethods.IsOptions(context.Request.Method) && requestMethod.Length > 0;
        headers.AccessControlAllowOrigin = origin;
        if (preflight)
        {
            headers.AccessControlAllowMethods = requestMethod;
            var requested = SplitValues(context.Request.Headers.AccessControlRequestHeaders);
            if (requested.Count > 0)
            {
                headers.AccessControlAllowHeaders = string.Join(",", requested);
            }
        }
        headers.AccessControlAllowCredentials = "true";
        if (preflight)
        {
            context.Response.StatusCode = StatusCodes.Status200OK;
            return Task.CompletedTask;
        }
        return next(context);
    }

    private static List<string> SplitValues(StringValues values)
    {
        var result = new List<string>();
        foreach (var value in values)
        {
            if (value is null)
            {
                continue;
            }
            foreach (var part in value.Split(','))
            {
                var trimmed = part.Trim();
                if (trimmed.Length > 0)
                {
                    result.Add(trimmed);
                }
            }
        }
        return result;
    }

    private static bool IsSameOrigin(HttpRequest request, string origin) =>
        string.Equals(origin, request.Scheme + "://" + request.Host.Value, StringComparison.OrdinalIgnoreCase);
}
