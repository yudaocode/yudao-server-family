namespace Yudao.Framework.Security;

/// <summary>
/// Java <c>@PermitAll</c>：免登录。只对登记的 HTTP 方法生效。
/// </summary>
[AttributeUsage(AttributeTargets.Method | AttributeTargets.Class)]
public sealed class PermitAllAttribute : Attribute;

/// <summary>
/// Java <c>@PreAuthorize("@ss.hasPermission('...')")</c> / <c>hasAnyPermissions(...)</c>：需要登录并拥有任一权限码。
/// 在参数绑定与校验之后判定（Spring 的方法拦截晚于参数解析）。
/// </summary>
[AttributeUsage(AttributeTargets.Method)]
public sealed class PreAuthorizeAttribute(params string[] permissions) : Attribute
{
    public IReadOnlyList<string> Permissions { get; } = permissions;
}
