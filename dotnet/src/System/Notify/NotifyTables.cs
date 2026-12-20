namespace Yudao.Module.System.Notify;

/// <summary>
/// 站内信模板与消息用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class NotifyTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_notify_template", ["id", "name", "code", "type", "nickname", "content", "params", "status", "remark",
            "creator", "create_time", "updater", "update_time", "deleted"]),
        new("system_notify_message", ["id", "user_id", "user_type", "template_id", "template_code", "template_type", "template_nickname",
            "template_content", "template_params", "read_status", "read_time", "creator", "create_time", "updater", "update_time", "deleted",
            "tenant_id"]),
    ];
}
