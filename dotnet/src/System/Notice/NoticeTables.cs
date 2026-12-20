namespace Yudao.Module.System.Notice;

/// <summary>
/// 通知公告用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class NoticeTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_notice", ["id", "title", "content", "type", "status", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
    ];
}
