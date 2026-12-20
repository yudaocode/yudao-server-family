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
    private static readonly string[] VaryValues = ["Origin", "Access-Control-Request-Method", "Access-Control-Request-Headers"];

    public Task InvokeAsync(HttpContext context)
    {
        var origin = context.Request.Headers.Origin.ToString();
        if (origin.Length == 0 || IsSameOrigin(context.Request, origin))
        {
            return next(context);
        }
        var requestMethod = context.Request.Headers.AccessControlRequestMethod.ToString();
        if (HttpMethods.IsOptions(context.Request.Method) && requestMethod.Length > 0)
        {
            var headers = context.Response.Headers;
            ApplyCommon(headers, origin);
            headers.AccessControlAllowMethods = requestMethod;
            var requested = SplitValues(context.Request.Headers.AccessControlRequestHeaders);
            if (requested.Count > 0)
            {
                headers.AccessControlAllowHeaders = string.Join(",", requested);
            }
            context.Response.StatusCode = StatusCodes.Status200OK;
            return Task.CompletedTask;
        }
        // 实际请求在响应头发出前再写：异常中间件写错误响应前会 Response.Clear()，直接写的头会被清掉，
        // 浏览器就读不到业务错误、401/403 这类 JSON（Java 的 CorsFilter 在链最前写头，错误响应同样带着）
        context.Response.OnStarting(static state =>
        {
            var (response, allowOrigin) = ((HttpResponse, string))state;
            ApplyCommon(response.Headers, allowOrigin);
            return Task.CompletedTask;
        }, (context.Response, origin));
        return next(context);
    }

    private static void ApplyCommon(IHeaderDictionary headers, string origin)
    {
        foreach (var vary in VaryValues)
        {
            if (!headers.Vary.Contains(vary))
            {
                headers.Append("Vary", vary);
            }
        }
        headers.AccessControlAllowOrigin = origin;
        headers.AccessControlAllowCredentials = "true";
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
