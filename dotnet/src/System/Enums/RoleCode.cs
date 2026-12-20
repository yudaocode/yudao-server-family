namespace Yudao.Module.System.Enums;

/// <summary>
/// 角色标识，对应 Java RoleCodeEnum。
/// </summary>
public static class RoleCode
{
    /// <summary>超级管理员。</summary>
    public const string SuperAdmin = "super_admin";

    /// <summary>租户管理员。</summary>
    public const string TenantAdmin = "tenant_admin";

    /// <summary>CRM 管理员。</summary>
    public const string CrmAdmin = "crm_admin";

    /// <summary>TENANT_ADMIN 的名称（创建租户时建的角色名）。</summary>
    public const string TenantAdminName = "租户管理员";
}
