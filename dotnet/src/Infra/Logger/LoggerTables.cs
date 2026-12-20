namespace Yudao.Module.Infra.Logger;

/// <summary>
/// API 访问日志与错误日志用到的表与列，由 <see cref="InfraModule.RequiredColumns"/> 汇总，启动时只读检查。
/// </summary>
internal static class LoggerTables
{
    internal static KeyValuePair<string, string[]>[] RequiredColumns { get; } =
    [
        new("infra_api_access_log", ["id", "trace_id", "user_id", "user_type", "application_name", "request_method", "request_url",
            "request_params", "response_body", "user_ip", "user_agent", "operate_module", "operate_name", "operate_type", "begin_time",
            "end_time", "duration", "result_code", "result_msg", "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
        new("infra_api_error_log", ["id", "trace_id", "user_id", "user_type", "application_name", "request_method", "request_url",
            "request_params", "user_ip", "user_agent", "exception_time", "exception_name", "exception_message",
            "exception_root_cause_message", "exception_stack_trace", "exception_class_name", "exception_file_name",
            "exception_method_name", "exception_line_number", "process_status", "process_time", "process_user_id",
            "creator", "create_time", "updater", "update_time", "deleted", "tenant_id"]),
    ];
}
