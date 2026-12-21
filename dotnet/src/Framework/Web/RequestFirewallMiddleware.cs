using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Http.Features;

namespace Yudao.Framework.Web;

/// <summary>
/// Tomcat 的编码斜杠拒绝与 Spring Security StrictHttpFirewall 对请求 URI 的检查：命中时直接返回 HTTP 400、空响应体
/// （HttpStatusRequestRejectedHandler#sendError(400)），不进入路由。只查原始请求目标里查询串之前的路径：
/// <list type="bullet">
/// <item><c>%2f</c>：Tomcat 默认 encodedSolidusHandling=reject，在进入任何过滤器之前返回 400；</item>
/// <item>StrictHttpFirewall 的默认拒绝项（不区分大小写）：分号（含编码）、编码的 <c>.</c>、反斜杠（含编码）、编码的 <c>%</c>、NUL、
/// 换行与回车、U+2028/U+2029 行分隔符（编码形式）；</item>
/// <item>路径不是规范形式：含 <c>//</c>，或有 <c>.</c>、<c>..</c> 段（StrictHttpFirewall#isNormalized）；</item>
/// <item>不可打印的 ASCII 字符（0x00–0x1F、0x7F）。</item>
/// </list>
/// 与 Go 一致排在 CORS 之后、API 访问日志之前，被拒绝的请求不写访问日志（Java 的 ApiAccessLogFilter 排在 Spring Security 之前，
/// 非编码斜杠的拒绝可能写一条）。请求头与参数名的控制字符由 Kestrel 先拒绝。
/// </summary>
internal sealed class RequestFirewallMiddleware(RequestDelegate next)
{
    private static readonly string[] RejectedFragments =
        ["%2f", ";", "%3b", "%2e", "\\", "%5c", "%25", "%00", "%0a", "%0d", "%e2%80%a8", "%e2%80%a9"];

    public Task InvokeAsync(HttpContext context)
    {
        if (Rejects(RawPath(context)))
        {
            context.Response.StatusCode = StatusCodes.Status400BadRequest;
            return Task.CompletedTask;
        }
        return next(context);
    }

    /// <summary>原始请求目标的路径部分；绝对形式只取路径。TestServer 等宿主不给原始目标时按解码后的路径重新编码。</summary>
    internal static string RawPath(HttpContext context)
    {
        var target = context.Features.Get<IHttpRequestFeature>()?.RawTarget;
        if (string.IsNullOrEmpty(target))
        {
            return (context.Request.PathBase + context.Request.Path).ToUriComponent();
        }
        var query = target.IndexOf('?', StringComparison.Ordinal);
        var path = query < 0 ? target : target[..query];
        var scheme = path.StartsWith('/') ? -1 : path.IndexOf("://", StringComparison.Ordinal);
        if (scheme >= 0)
        {
            var slash = path.IndexOf('/', scheme + 3);
            path = slash < 0 ? "/" : path[slash..];
        }
        return path;
    }

    internal static bool Rejects(string path)
    {
        foreach (var c in path)
        {
            if (c < 0x20 || c == 0x7F)
            {
                return true;
            }
        }
        foreach (var fragment in RejectedFragments)
        {
            if (path.Contains(fragment, StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
        }
        return !IsNormalized(path);
    }

    /// <summary>StrictHttpFirewall#isNormalized：不含 <c>//</c>，也没有 <c>.</c>、<c>..</c> 段。</summary>
    private static bool IsNormalized(string path)
    {
        if (path.Contains("//", StringComparison.Ordinal))
        {
            return false;
        }
        foreach (var segment in path.Split('/'))
        {
            if (segment is "." or "..")
            {
                return false;
            }
        }
        return true;
    }
}
