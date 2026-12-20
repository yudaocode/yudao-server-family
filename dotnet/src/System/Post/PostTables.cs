namespace Yudao.Module.System.Post;

/// <summary>
/// 岗位与用户岗位用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class PostTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_post", ["id", "code", "name", "sort", "status", "remark", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
        new("system_user_post", ["id", "user_id", "post_id", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
    ];
}
