using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Module.System.OAuth2;
using Yudao.Module.System.Permission;
using Yudao.Module.System.Tenant;

namespace Yudao.Module.System.Security;

/// <summary>
/// Framework 安全能力的 System 实现：令牌校验、权限判定、租户校验（对应 Java OAuth2TokenCommonApi、PermissionCommonApi、
/// TenantFrameworkService）。权限撤销与令牌失效以数据库为准，查询失败时抛出，按系统异常拒绝。
/// </summary>
internal sealed class SystemSecurityBackend(
    OAuth2TokenService tokens,
    PermissionService permissions,
    TenantService tenants) : ISecurityBackend
{
    public Task<LoginUser?> CheckAccessTokenAsync(string token, CancellationToken cancellationToken) =>
        tokens.CheckAccessTokenAsync(token);

    public Task<bool> HasAnyPermissionsAsync(LoginUser user, long tenantId, IReadOnlyList<string> permissionCodes, CancellationToken cancellationToken) =>
        permissions.HasAnyPermissionsAsync(TenantScope.Of(tenantId), user.Id, permissionCodes);

    public Task ValidTenantAsync(long tenantId, CancellationToken cancellationToken) => tenants.ValidTenantAsync(tenantId);

    public Task<Framework.DataPermission.DeptDataPermissionResp> GetDeptDataPermissionAsync(long tenantId, long userId, CancellationToken cancellationToken) =>
        permissions.GetDeptDataPermissionAsync(TenantScope.Of(tenantId), userId);
}
