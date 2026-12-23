using System.Globalization;
using Microsoft.AspNetCore.Http;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web.Binding;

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

    /// <summary>本次请求已算出的数据范围（Java 缓存在 LoginUser 的 context 里）。</summary>
    public DataPermission.DataPermissionScope? DataScope { get; set; }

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

    /// <summary>当前登录用户编号（写 creator、updater 用），匿名时为 null。</summary>
    public static long? GetLoginUserId(this HttpContext context) => context.GetLoginUser()?.Id;

    /// <summary>
    /// 当前请求的部门数据范围，对应 Java DeptDataPermissionRule#getExpression：未登录、非管理员时规则不生效；正在访问其它租户
    /// （visit-tenant-id）时跳过（skipPermissionCheck）；其余按当前租户查询登录用户的部门数据权限，同一请求只查一次。
    /// </summary>
    public static async Task<DataPermission.DataPermissionScope> GetDataScopeAsync(this HttpContext context)
    {
        var state = RequestSecurityState.Of(context);
        if (state.DataScope is { } cached)
        {
            return cached;
        }
        var user = state.User;
        DataPermission.DataPermissionScope scope;
        if (user is null)
        {
            scope = DataPermission.DataPermissionScope.Ignore("未登录，数据权限规则不生效");
        }
        else if (user.UserType != UserType.Admin)
        {
            scope = DataPermission.DataPermissionScope.Ignore("非管理员，数据权限规则不生效");
        }
        else if (user.IsVisiting)
        {
            scope = DataPermission.DataPermissionScope.Ignore("跨租户访问 skipPermissionCheck");
        }
        else
        {
            // 租户守卫已按登录用户补齐租户；仍没有时不放开数据范围（Java 按空租户取数据权限时空指针）
            var tenantId = state.TenantId ?? throw new InvalidOperationException("已登录但没有租户上下文，无法计算数据范围");
            var backend = context.RequestServices.GetService(typeof(ISecurityBackend)) as ISecurityBackend
                ?? throw new InvalidOperationException("没有注册 ISecurityBackend");
            var permission = await backend.GetDeptDataPermissionAsync(tenantId, user.Id, context.RequestAborted).ConfigureAwait(false);
            scope = DataPermission.DataPermissionScope.Of(user.Id, permission);
        }
        state.DataScope = scope;
        return scope;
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
    /// 操作日志的操作人与请求信息（LogRecordServiceImpl#fillUserFields、fillRequestFields：请求地址取 getRequestURI，不含查询串）。
    /// </summary>
    public static OperateLog.OperateLogRequest GetOperateLogRequest(this HttpContext context)
    {
        var user = context.GetLoginUser();
        return new OperateLog.OperateLogRequest(user?.Id, user?.UserType ?? 0, context.Request.Method,
            context.Request.PathBase.Add(context.Request.Path).ToUriComponent(), context.GetClientIp(), context.GetUserAgent());
    }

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
        if (!StringUtils.HasText(token))
        {
            return "";
        }
        var index = token.IndexOf("Bearer ", StringComparison.Ordinal);
        return index >= 0 ? StringUtils.Trim(token[(index + 7)..]) : token;
    }
}
