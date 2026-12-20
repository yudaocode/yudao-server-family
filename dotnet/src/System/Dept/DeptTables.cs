namespace Yudao.Module.System.Dept;

/// <summary>
/// 部门用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class DeptTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_dept", ["id", "name", "parent_id", "sort", "leader_user_id", "phone", "email", "status",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
    ];
}
