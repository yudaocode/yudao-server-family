namespace Yudao.Module.System.Tenant;

/// <summary>
/// 租户与租户套餐用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class TenantTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_tenant", ["id", "name", "contact_user_id", "contact_name", "contact_mobile", "status", "websites", "package_id", "expire_time",
            "account_count", "creator", "create_time", "updater", "update_time", "deleted"]),
        new("system_tenant_package", ["id", "name", "status", "remark", "menu_ids", "creator", "create_time", "updater", "update_time", "deleted"]),
    ];
}
