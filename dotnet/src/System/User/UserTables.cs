namespace Yudao.Module.System.User;

/// <summary>
/// 用户用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class UserTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_users", ["id", "username", "password", "nickname", "remark", "dept_id", "post_ids", "email", "mobile", "sex", "avatar",
            "status", "login_ip", "login_date", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
    ];
}
