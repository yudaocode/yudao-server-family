using System.Buffers;
using System.Globalization;
using System.Text.Unicode;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Http.Features;

namespace Yudao.Framework.Web;

/// <summary>
/// Tomcat 与 Spring Security StrictHttpFirewall 对请求方法和请求目标的检查：命中时直接返回错误响应、空响应体，不进入路由。
/// Java 的状态码相同；响应体在方法被拒时为空，在路径被拒时是 Tomcat 的错误页或 401 的 JSON，这里不区分。
/// 除未编码的字符外，只查原始请求目标里查询串之前的路径：
/// <list type="bullet">
/// <item>方法不是 DELETE、GET、HEAD、OPTIONS、PATCH、POST、PUT（StrictHttpFirewall 的默认允许列表，区分大小写）；</item>
/// <item>路径或查询串里有未编码的控制字符、非 ASCII 字符或 <c>"#&lt;&gt;[\]^`{|}</c>（Tomcat），编码后的写法放行；</item>
/// <item>路径的百分号编码不完整，或解出的字节不是合法的 UTF-8（Tomcat）；</item>
/// <item><c>%2f</c>：Tomcat 默认 encodedSolidusHandling=reject，在进入任何过滤器之前返回 400；</item>
/// <item>StrictHttpFirewall 的默认拒绝项（不区分大小写）：分号（含编码）、编码的 <c>.</c>、反斜杠（含编码）、编码的 <c>%</c>、NUL、
/// 换行与回车、U+2028/U+2029 行分隔符（编码形式）；</item>
/// <item>路径不是规范形式：含 <c>//</c>，或有 <c>.</c>、<c>..</c> 段（StrictHttpFirewall#isNormalized）。</item>
/// </list>
/// 与 Go 一致排在 CORS 之后、API 访问日志之前，被拒绝的请求不写访问日志（Java 的 ApiAccessLogFilter 排在 Spring Security 之前，
/// 非编码斜杠的拒绝可能写一条）。请求头与参数名的控制字符由 Kestrel 先拒绝。
/// </summary>
internal sealed class RequestFirewallMiddleware(RequestDelegate next)
{
    private static readonly string[] RejectedFragments =
        ["%2f", ";", "%3b", "%2e", "%5c", "%25", "%00", "%0a", "%0d", "%e2%80%a8", "%e2%80%a9"];

    /// <summary>Tomcat 不接受的未编码字符（HttpParser 的 relaxedPathChars、relaxedQueryChars 默认为空）。</summary>
    private static readonly SearchValues<char> Unencoded = SearchValues.Create("\"#<>[\\]^`{|}");

    public Task InvokeAsync(HttpContext context)
    {
        var target = context.Features.Get<IHttpRequestFeature>()?.RawTarget;
        if (context.Request.Method == "OPTIONS" && target == "*")
        {
            context.Response.StatusCode = StatusCodes.Status200OK;
            context.Response.Headers.Allow = "GET,CONNECT";
            return Task.CompletedTask;
        }
        if (context.Request.Method == "CONNECT")
        {
            context.Response.StatusCode = StatusCodes.Status501NotImplemented;
            return Task.CompletedTask;
        }
        if (context.Request.Method is not ("DELETE" or "GET" or "HEAD" or "OPTIONS" or "PATCH" or "POST" or "PUT")
            || HasIllegalChar(context.Request.QueryString.Value) || Rejects(RawPath(context)))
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
        if (HasIllegalChar(path))
        {
            return true;
        }
        foreach (var fragment in RejectedFragments)
        {
            if (path.Contains(fragment, StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
        }
        return !IsNormalized(path) || !IsDecodable(path);
    }

    private static bool HasIllegalChar(ReadOnlySpan<char> text) => text.ContainsAnyExceptInRange(' ', '~') || text.ContainsAny(Unencoded);

    /// <summary>百分号编码完整，且解出的字节是合法的 UTF-8。此时路径里只剩可打印的 ASCII 字符。</summary>
    private static bool IsDecodable(string path)
    {
        var bytes = new byte[path.Length];
        var count = 0;
        for (var i = 0; i < path.Length; i++)
        {
            var value = (byte)path[i];
            if (path[i] == '%')
            {
                if (i + 2 >= path.Length
                    || !byte.TryParse(path.AsSpan(i + 1, 2), NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out value))
                {
                    return false;
                }
                i += 2;
            }
            bytes[count++] = value;
        }
        return Utf8.IsValid(bytes.AsSpan(0, count));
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
