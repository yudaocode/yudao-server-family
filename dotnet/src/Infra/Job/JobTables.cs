namespace Yudao.Module.Infra.Job;

/// <summary>
/// 定时任务与执行日志用到的表与列，由 <see cref="InfraModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class JobTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("infra_job", ["id", "name", "status", "handler_name", "handler_param", "cron_expression", "retry_count", "retry_interval",
            "monitor_timeout", "creator", "create_time", "updater", "update_time", "deleted"]),
        new("infra_job_log", ["id", "job_id", "handler_name", "handler_param", "execute_index", "begin_time", "end_time", "duration", "status",
            "result", "creator", "create_time", "updater", "update_time", "deleted"]),
    ];
}
