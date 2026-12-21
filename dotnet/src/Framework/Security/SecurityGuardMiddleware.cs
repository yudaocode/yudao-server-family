using Microsoft.AspNetCore.Authentication;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Routing;
using Microsoft.Extensions.Logging;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Multipart;

namespace Yudao.Framework.Security;

/// <summary>
/// 路由之后、MVC 之前的守卫，按 Java 的处理顺序：用户类型不符（403）→ Spring Security 登录要求（401）→
/// TenantSecurityWebFilter（越权 403、未传租户 400、租户无效按业务错误）→ TenantVisitContextInterceptor（切换租户）。
/// 权限码（@PreAuthorize）在参数绑定与校验之后由 <see cref="PermissionFilter"/> 判定。
/// 未匹配的路由返回 404、方法不匹配返回 405（之前同样先过登录与租户守卫）。
/// </summary>
internal sealed partial class SecurityGuardMiddleware(
    RequestDelegate next,
    ISecurityBackend backend,
    EndpointDataSource endpoints,
    ILogger<SecurityGuardMiddleware> logger)
{
    private static readonly ServiceException TenantForbidden = new(GlobalErrorCodes.Forbidden.Code, "您无权访问该租户的数据");
    private static readonly ServiceException TenantMissing = new(GlobalErrorCodes.BadRequest.Code, "请求的租户标识未传递，请进行排查");
    private static readonly ServiceException VisitForbidden = new(GlobalErrorCodes.Forbidden.Code, "您无权切换租户");

    /// <summary>
    /// 不处理 visit-tenant-id 的路径（yudao.tenant.ignore-visit-urls；<c>/**</c> 也匹配前缀本身）。
    /// </summary>
    private static readonly string[] IgnoreVisitPrefixes = ["/admin-api/system/user/profile", "/admin-api/system/auth"];

    private IReadOnlyList<string>? _tenantIgnorePatterns;
    private IReadOnlyList<string>? _pathPermitAllPatterns;

    public async Task InvokeAsync(HttpContext context)
    {
        var state = RequestSecurityState.Of(context);
        var path = context.Request.Path.Value ?? "";
        if (state.UserTypeDenied)
        {
            await context.ForbidAsync(TokenAuthenticationHandler.SchemeName).ConfigureAwait(false);
            return;
        }
        // 只认按 Java 规则（区分大小写、不容忍多余的结尾斜杠）命中的端点；只是 ASP.NET 路由命中的按未匹配处理，不进入 Action
        var endpoint = RouteMatching.ExactEndpoint(context);
        if (endpoint is null)
        {
            var methodNotAllowed = context.GetEndpoint() is { } matched && RouteMatching.IsMethodNotAllowed(matched)
                && RouteMatching.AnyExact(endpoints, path);
            await HandleUnmatchedAsync(context, state, path, !methodNotAllowed).ConfigureAwait(false);
            return;
        }
        var permitAll = (endpoint.Metadata.GetMetadata<PermitAllAttribute>() is not null && !HttpMethods.IsHead(context.Request.Method))
            || endpoint.Metadata.GetMetadata<PathPermitAllAttribute>() is not null;
        if (!permitAll && state.User is null)
        {
            await context.ChallengeAsync(TokenAuthenticationHandler.SchemeName).ConfigureAwait(false);
            return;
        }
        if (endpoint.Metadata.GetMetadata<NonApiEndpointAttribute>() is { } nonApi)
        {
            await ServletMultipart.CheckAsync(context).ConfigureAwait(false);
            ApiLogState.EnterDispatcher(context, endpoint);
            if (nonApi.VisitTenant && state.User is not null)
            {
                await VisitTenantAsync(context, state, path).ConfigureAwait(false);
            }
            await next(context).ConfigureAwait(false);
            return;
        }
        var tenantIgnore = endpoint.Metadata.GetMetadata<TenantIgnoreAttribute>() is not null;
        await CheckTenantAsync(context, state, tenantIgnore, path).ConfigureAwait(false);
        // DispatcherServlet#checkMultipart：multipart 解析失败在查找处理器之前报错（免登录接口同样触发）
        await ServletMultipart.CheckAsync(context).ConfigureAwait(false);
        // 过滤器阶段到此为止：之后切换租户（拦截器）与 Action 的异常由 GlobalExceptionHandler 处理
        ApiLogState.EnterDispatcher(context, endpoint);
        if (state.User is not null)
        {
            await VisitTenantAsync(context, state, path).ConfigureAwait(false);
        }
        await next(context).ConfigureAwait(false);
    }

    /// <summary>
    /// 未匹配的路由（404）与方法不匹配（405）：未登录 401；已登录时 /admin-api、/app-api 下先过租户守卫（是否忽略租户按路径），
    /// 未匹配的路由还要过切换租户的校验（Java 的静态资源映射同样挂着 TenantVisitContextInterceptor）。
    /// </summary>
    private async Task HandleUnmatchedAsync(HttpContext context, RequestSecurityState state, string path, bool notFound)
    {
        if (state.User is null && !(!notFound && IsPathPermitAll(path)))
        {
            await context.ChallengeAsync(TokenAuthenticationHandler.SchemeName).ConfigureAwait(false);
            return;
        }
        if (IsApiPath(path))
        {
            await CheckTenantAsync(context, state, IsTenantIgnorePath(path), path).ConfigureAwait(false);
        }
        // DispatcherServlet#checkMultipart 先于查找处理器：multipart 解析失败时不再返回 404、405，也不做切换租户的校验
        await ServletMultipart.CheckAsync(context).ConfigureAwait(false);
        // 404、405 由 DispatcherServlet 抛出、GlobalExceptionHandler 处理，没有处理器
        ApiLogState.EnterDispatcher(context, null);
        if (notFound)
        {
            await VisitTenantAsync(context, state, path).ConfigureAwait(false);
            // 资源路径取自 /** 映射内的路径（PathPattern#extractPathWithinPattern），去掉首尾的 /；
            // Java 实跑 GET /admin-api/system/tenant/simple-list/ 得到「请求地址不存在:admin-api/system/tenant/simple-list」
            throw new ServiceException(GlobalErrorCodes.NotFound.Code, "请求地址不存在:" + path.Trim('/'));
        }
        throw new ServiceException(GlobalErrorCodes.MethodNotAllowed.Code,
            $"请求方法不正确:Request method '{context.Request.Method}' is not supported");
    }

    /// <summary>
    /// TenantSecurityWebFilter#doFilterInternal：已登录时请求租户与用户租户不一致返回 403，未传租户时取用户的租户；
    /// 非忽略租户的接口要求有租户并校验租户合法；忽略租户的接口不校验。
    /// </summary>
    private async Task CheckTenantAsync(HttpContext context, RequestSecurityState state, bool ignore, string path)
    {
        if (state.User is { } user)
        {
            if (state.TenantId is null)
            {
                state.TenantId = user.TenantId;
            }
            else if (state.TenantId != user.TenantId)
            {
                LogTenantForbidden(logger, user.TenantId, user.Id, state.TenantId.Value, path);
                throw TenantForbidden;
            }
        }
        if (ignore)
        {
            state.TenantIgnore = true;
            return;
        }
        if (state.TenantId is not { } tenantId)
        {
            LogTenantMissing(logger, path);
            throw TenantMissing;
        }
        await backend.ValidTenantAsync(tenantId, context.RequestAborted).ConfigureAwait(false);
    }

    /// <summary>
    /// TenantVisitContextInterceptor#preHandle：visit-tenant-id 与当前租户不同、路径不在排除列表时，要求 system:tenant:visit
    /// 权限，之后切换到目标租户（权限码判定随之跳过）。与 Java 一致，不校验目标租户是否存在、启用或过期。
    /// </summary>
    private async Task VisitTenantAsync(HttpContext context, RequestSecurityState state, string path)
    {
        var visit = RequestSecurityState.HeaderLong(context, SecurityConstants.VisitTenantIdHeader);
        if (visit is null || visit == state.TenantId || IsIgnoreVisitPath(path))
        {
            return;
        }
        if (state.TenantId is not { } tenantId)
        {
            throw new InvalidOperationException("切换租户时 TenantContextHolder 不存在租户编号");
        }
        var user = state.User!;
        var granted = await backend.HasAnyPermissionsAsync(user, tenantId, [SecurityConstants.VisitTenantPermission], context.RequestAborted)
            .ConfigureAwait(false);
        if (!granted)
        {
            throw VisitForbidden;
        }
        state.User = user with { VisitTenantId = visit };
        state.TenantId = visit;
    }

    private static bool IsIgnoreVisitPath(string path) =>
        IgnoreVisitPrefixes.Any(prefix => path == prefix || path.StartsWith(prefix + "/", StringComparison.Ordinal));

    private static bool IsApiPath(string path) =>
        path.StartsWith("/admin-api", StringComparison.Ordinal) || path.StartsWith("/app-api", StringComparison.Ordinal);

    /// <summary>
    /// TenantSecurityWebFilter#isIgnoreUrl：@TenantIgnore 接口的路径按 AntPathMatcher 匹配请求路径，不区分 HTTP 方法。
    /// </summary>
    private bool IsTenantIgnorePath(string path)
    {
        _tenantIgnorePatterns ??= PatternsWith<TenantIgnoreAttribute>();
        return _tenantIgnorePatterns.Any(pattern => AntPath.Match(pattern, path));
    }

    /// <summary>
    /// 模块按路径放行、不限方法的接口（<see cref="PathPermitAllAttribute"/>）：方法不匹配（405）时同样免登录，之后照常 405。
    /// 未匹配的路由（404）不受影响。
    /// </summary>
    private bool IsPathPermitAll(string path)
    {
        _pathPermitAllPatterns ??= PatternsWith<PathPermitAllAttribute>();
        return _pathPermitAllPatterns.Any(pattern => AntPath.Match(pattern, path));
    }

    private List<string> PatternsWith<TAttribute>() where TAttribute : Attribute =>
        endpoints.Endpoints.OfType<RouteEndpoint>()
            .Where(endpoint => endpoint.Metadata.GetMetadata<TAttribute>() is not null)
            .Select(RouteMatching.Pattern)
            .Distinct(StringComparer.Ordinal)
            .ToList();

    [LoggerMessage(Level = LogLevel.Error, Message = "越权访问租户 userTenant={UserTenant} userId={UserId} tenantId={TenantId} path={Path}")]
    private static partial void LogTenantForbidden(ILogger logger, long userTenant, long userId, long tenantId, string path);

    [LoggerMessage(Level = LogLevel.Error, Message = "未传递租户编号 path={Path}")]
    private static partial void LogTenantMissing(ILogger logger, string path);
}

/// <summary>
/// AntPathMatcher#match 在登记路由用到的写法上的语义：按 <c>/</c> 分段、忽略空段，字面段逐段相等，<c>{参数}</c> 与 <c>*</c> 匹配一个
/// 非空段，<c>**</c> 匹配零到多段；段都匹配时，不含 <c>**</c> 的模式要求两者是否以 <c>/</c> 结尾一致。
/// </summary>
internal static class AntPath
{
    public static bool Match(string pattern, string path)
    {
        if (pattern.StartsWith('/') != path.StartsWith('/'))
        {
            return false;
        }
        var patternParts = pattern.Split('/', StringSplitOptions.RemoveEmptyEntries);
        var pathParts = path.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (!MatchParts(patternParts, 0, pathParts, 0))
        {
            return false;
        }
        return patternParts.Contains("**") || pattern.EndsWith('/') == path.EndsWith('/');
    }

    private static bool MatchParts(string[] pattern, int pi, string[] path, int si)
    {
        if (pi == pattern.Length)
        {
            return si == path.Length;
        }
        var part = pattern[pi];
        if (part == "**")
        {
            for (var next = si; next <= path.Length; next++)
            {
                if (MatchParts(pattern, pi + 1, path, next))
                {
                    return true;
                }
            }
            return false;
        }
        if (si == path.Length)
        {
            return false;
        }
        var variable = part == "*" || (part.StartsWith('{') && part.EndsWith('}'));
        return (variable || part == path[si]) && MatchParts(pattern, pi + 1, path, si + 1);
    }
}
