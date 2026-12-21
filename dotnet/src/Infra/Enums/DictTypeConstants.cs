namespace Yudao.Module.Infra.Enums;

/// <summary>
/// 字典类型，对应 Java infra 模块的 DictTypeConstants（Excel 导出的字典转换用）。
/// </summary>
internal static class DictTypeConstants
{
    /// <summary>用户类型。</summary>
    public const string UserType = "user_type";

    /// <summary>定时任务状态。</summary>
    public const string JobStatus = "infra_job_status";

    /// <summary>定时任务日志状态。</summary>
    public const string JobLogStatus = "infra_job_log_status";

    /// <summary>API 错误日志的处理状态。</summary>
    public const string ApiErrorLogProcessStatus = "infra_api_error_log_process_status";

    /// <summary>参数配置类型。</summary>
    public const string ConfigType = "infra_config_type";

    /// <summary>Boolean 是否类型。</summary>
    public const string BooleanString = "infra_boolean_string";

    /// <summary>操作类型。</summary>
    public const string OperateType = "infra_operate_type";
}
