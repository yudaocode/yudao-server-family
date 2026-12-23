namespace Yudao.Framework.Security;

/// <summary>
/// Java <c>@PermitAll</c>：免登录。只对登记的 HTTP 方法生效：GET 接口同时接受的 HEAD 不在内（Spring Security 按映射的方法放行），
/// 匿名 HEAD 返回未登录。
/// </summary>
[AttributeUsage(AttributeTargets.Method | AttributeTargets.Class)]
public sealed class PermitAllAttribute : Attribute;

/// <summary>
/// 模块的 Java <c>AuthorizeRequestsCustomizer</c> 按路径放行（<c>permitAll()</c>，不限 HTTP 方法）的接口，例如文件下载
/// <c>/admin-api/infra/file/*/get/**</c>：该端点路由模板覆盖的路径，任何方法都免登录（方法不匹配时照常 405）。
/// </summary>
[AttributeUsage(AttributeTargets.Method)]
public sealed class PathPermitAllAttribute : Attribute;

/// <summary>
/// 不在 <c>/admin-api</c>、<c>/app-api</c> 下的端点（<c>/infra/ws</c>、<c>/infra/sse/*</c>）：Java 的 TenantSecurityWebFilter 只处理 API 前缀，
/// 这里不过租户守卫；登录要求照常（<see cref="PermitAllAttribute"/>、<see cref="PathPermitAllAttribute"/> 放行的除外）。
/// <paramref name="visitTenant"/> 为 true 时照常处理 visit-tenant-id（Spring MVC 的 TenantVisitContextInterceptor 挂在 Controller 上），
/// WebSocket 的握手不经过 MVC 拦截器，为 false。
/// </summary>
[AttributeUsage(AttributeTargets.Method | AttributeTargets.Class)]
public sealed class NonApiEndpointAttribute(bool visitTenant) : Attribute
{
    public bool VisitTenant { get; } = visitTenant;
}

/// <summary>
/// Java <c>@PreAuthorize("@ss.hasPermission('...')")</c> / <c>hasAnyPermissions(...)</c>：需要登录并拥有任一权限码。
/// 在参数绑定与校验之后判定（Spring 的方法拦截晚于参数解析）。
/// </summary>
[AttributeUsage(AttributeTargets.Method)]
public sealed class PreAuthorizeAttribute(params string[] permissions) : Attribute
{
    public IReadOnlyList<string> Permissions { get; } = permissions;
}

/// <summary>
/// Java <c>@PreAuthorize("@ss.hasScope('...')")</c>：访问令牌的授权范围必须包含该 scope。判定时机与 <see cref="PreAuthorizeAttribute"/> 相同。
/// </summary>
[AttributeUsage(AttributeTargets.Method)]
public sealed class PreAuthorizeScopeAttribute(string scope) : Attribute
{
    public string Scope { get; } = scope;
}
