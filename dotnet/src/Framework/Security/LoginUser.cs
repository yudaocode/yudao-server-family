namespace Yudao.Framework.Security;

/// <summary>
/// 安全相关常量，对应 Java yudao.security 配置与 UserTypeEnum。
/// </summary>
public static class SecurityConstants
{
    /// <summary>认证令牌请求头，值为 <c>Bearer {token}</c>（yudao.security.token-header）。</summary>
    public const string TokenHeader = "Authorization";

    /// <summary>认证令牌参数，用于无法带请求头的场景（yudao.security.token-parameter）。</summary>
    public const string TokenParameter = "token";

    /// <summary>租户编号请求头。</summary>
    public const string TenantIdHeader = "tenant-id";

    /// <summary>访问（切换）的租户编号请求头。</summary>
    public const string VisitTenantIdHeader = "visit-tenant-id";

    /// <summary>切换租户需要的权限（TenantVisitContextInterceptor）。</summary>
    public const string VisitTenantPermission = "system:tenant:visit";

    /// <summary>UserTypeEnum.MEMBER。</summary>
    public const int UserTypeMember = 1;

    /// <summary>UserTypeEnum.ADMIN。</summary>
    public const int UserTypeAdmin = 2;
}

/// <summary>
/// 登录用户，对应 Java LoginUser。
/// </summary>
public sealed record LoginUser
{
    public required long Id { get; init; }

    public required int UserType { get; init; }

    public required long TenantId { get; init; }

    public IReadOnlyList<string> Scopes { get; init; } = [];

    public required DateTime ExpiresTime { get; init; }

    /// <summary>访问令牌里的用户信息（nickname、deptId）。</summary>
    public IReadOnlyDictionary<string, string> Info { get; init; } = new Dictionary<string, string>();

    /// <summary>切换后的访问租户（visit-tenant-id），未切换时为 null。</summary>
    public long? VisitTenantId { get; init; }

    /// <summary>是否正在访问其它租户。</summary>
    public bool IsVisiting => VisitTenantId is { } visit && visit != TenantId;
}

/// <summary>
/// Framework 反向调用的认证、授权与租户校验能力，由 System 模块实现、Server 注册到 DI
/// （对应 Java OAuth2TokenCommonApi、PermissionCommonApi、TenantFrameworkService）。
/// </summary>
public interface ISecurityBackend
{
    /// <summary>
    /// 校验访问令牌：不存在或过期返回 null（调用方按匿名处理）；数据库故障等抛出，按系统异常拒绝请求。
    /// </summary>
    Task<LoginUser?> CheckAccessTokenAsync(string token, CancellationToken cancellationToken);

    /// <summary>用户在租户内是否拥有任一权限（PermissionService#hasAnyPermissions）。</summary>
    Task<bool> HasAnyPermissionsAsync(LoginUser user, long tenantId, IReadOnlyList<string> permissions, CancellationToken cancellationToken);

    /// <summary>校验租户存在、启用且未过期（TenantFrameworkService#validTenant），不通过抛业务异常。</summary>
    Task ValidTenantAsync(long tenantId, CancellationToken cancellationToken);

    /// <summary>用户在租户内的部门数据权限（PermissionCommonApi#getDeptDataPermissionResp）。</summary>
    Task<DataPermission.DeptDataPermissionResp> GetDeptDataPermissionAsync(long tenantId, long userId, CancellationToken cancellationToken);
}
