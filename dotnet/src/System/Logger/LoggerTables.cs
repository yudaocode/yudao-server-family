namespace Yudao.Module.System.Logger;

/// <summary>
/// 操作日志与登录日志用到的表与列，由 <see cref="SystemModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class LoggerTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("system_operate_log", ["id", "trace_id", "user_id", "user_type", "type", "sub_type", "biz_id", "action", "extra",
            "request_method", "request_url", "user_ip", "user_agent", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
        new("system_login_log", ["id", "log_type", "trace_id", "user_id", "user_type", "username", "result", "user_ip", "user_agent",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
    ];
}
