namespace Yudao.Module.System.Permission;

/// <summary>
/// 角色、菜单与授权用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class PermissionTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_role", ["id", "name", "code", "sort", "data_scope", "data_scope_dept_ids", "status", "type", "remark",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
        new("system_menu", ["id", "name", "permission", "type", "sort", "parent_id", "path", "icon", "component", "component_name",
            "status", "visible", "keep_alive", "always_show", "creator", "create_time", "updater", "update_time", "deleted"]),
        new("system_user_role", ["id", "user_id", "role_id", "deleted", "tenant_id"]),
        new("system_role_menu", ["id", "role_id", "menu_id", "deleted", "tenant_id"]),
    ];
}
