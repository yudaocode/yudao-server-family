using System.Globalization;
using Microsoft.AspNetCore.Http;
using Yudao.Framework.Common;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;

namespace Yudao.Framework.Web;

/// <summary>
/// 一次请求的认证与租户状态，对应 Java SecurityContextHolder 里的 LoginUser 与 TenantContextHolder。
/// </summary>
internal sealed class RequestSecurityState
{
    private static readonly object Key = new();

    public LoginUser? User { get; set; }

    /// <summary>令牌有效但用户类型与路径前缀不符（Java TokenAuthenticationFilter 抛 AccessDeniedException）。</summary>
    public bool UserTypeDenied { get; set; }

    /// <summary>当前租户（tenant-id 请求头，登录后按用户租户补齐，切换租户后为目标租户）。</summary>
    public long? TenantId { get; set; }

    /// <summary>当前接口是否 @TenantIgnore。</summary>
    public bool TenantIgnore { get; set; }

    public static RequestSecurityState Of(HttpContext context)
    {
        if (context.Items.TryGetValue(Key, out var value) && value is RequestSecurityState state)
        {
            return state;
        }
        state = new RequestSecurityState { TenantId = HeaderLong(context, SecurityConstants.TenantIdHeader) };
        context.Items[Key] = state;
        return state;
    }

    /// <summary>
    /// 解析请求头里的编号，非整数按未传处理。
    /// </summary>
    internal static long? HeaderLong(HttpContext context, string name)
    {
        var value = context.Request.Headers[name].ToString();
        return long.TryParse(value, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var number) ? number : null;
    }
}

/// <summary>
/// Controller 取用请求上下文的入口：登录用户、租户作用域、客户端 IP 与 User-Agent。
/// </summary>
public static class HttpContextExtensions
{
    private static readonly ServiceException TenantMissing =
        new(GlobalErrorCodes.BadRequest.Code, "请求的租户标识未传递，请进行排查");

    /// <summary>当前登录用户，匿名时为 null。</summary>
    public static LoginUser? GetLoginUser(this HttpContext context) => RequestSecurityState.Of(context).User;

    /// <summary>当前登录用户；没有时（守卫漏配）按系统异常。</summary>
    public static LoginUser GetRequiredLoginUser(this HttpContext context) =>
        context.GetLoginUser() ?? throw new InvalidOperationException("受保护接口缺少登录用户上下文");

    /// <summary>
    /// 当前请求的租户作用域：@TenantIgnore 接口为忽略租户；需要租户却没有时返回 400。
    /// </summary>
    public static TenantScope GetTenantScope(this HttpContext context)
    {
        var state = RequestSecurityState.Of(context);
        if (state.TenantIgnore)
        {
            return TenantScope.Ignore("@TenantIgnore 接口");
        }
        return state.TenantId is { } id ? TenantScope.Of(id) : throw TenantMissing;
    }

    /// <summary>
    /// 对应 Hutool ServletUtil#getClientIP：依次读代理头，取第一个非 unknown 的地址，最后用连接地址。
    /// </summary>
    public static string GetClientIp(this HttpContext context)
    {
        string[] headers = ["X-Forwarded-For", "X-Real-IP", "Proxy-Client-IP", "WL-Proxy-Client-IP", "HTTP_CLIENT_IP", "HTTP_X_FORWARDED_FOR"];
        foreach (var header in headers)
        {
            var value = context.Request.Headers[header].ToString();
            if (value.Length == 0)
            {
                continue;
            }
            foreach (var part in value.Split(','))
            {
                var ip = part.Trim();
                if (ip.Length > 0 && !ip.Equals("unknown", StringComparison.OrdinalIgnoreCase))
                {
                    return ip;
                }
            }
        }
        var remote = context.Connection.RemoteIpAddress;
        if (remote is null)
        {
            return "";
        }
        return (remote.IsIPv4MappedToIPv6 ? remote.MapToIPv4() : remote).ToString();
    }

    /// <summary>请求的 User-Agent，没有时为空串。</summary>
    public static string GetUserAgent(this HttpContext context) => context.Request.Headers.UserAgent.ToString();

    /// <summary>
    /// 对应 Java SecurityFrameworkUtils#obtainAuthorization：先取 Authorization 请求头，为空再取 token 参数（查询串、表单体）；
    /// 没有可见字符时返回空串；含 <c>Bearer </c> 时取其后的部分并去掉首尾空白，否则原样返回。
    /// </summary>
    public static async Task<string> ObtainAuthorizationAsync(this HttpContext context)
    {
        var token = context.Request.Headers[SecurityConstants.TokenHeader].ToString();
        if (token.Length == 0)
        {
            token = await ServletParameters.GetAsync(context, SecurityConstants.TokenParameter).ConfigureAwait(false) ?? "";
        }
        if (!JavaText.HasText(token))
        {
            return "";
        }
        var index = token.IndexOf("Bearer ", StringComparison.Ordinal);
        return index >= 0 ? JavaText.Trim(token[(index + 7)..]) : token;
    }
}
