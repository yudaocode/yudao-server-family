namespace Yudao.Module.Infra.Enums;

/// <summary>
/// API 错误日志的处理状态，对应 Java ApiErrorLogProcessStatusEnum。
/// </summary>
public static class ApiErrorLogProcessStatus
{
    /// <summary>未处理。</summary>
    public const int Init = 0;

    /// <summary>已处理。</summary>
    public const int Done = 1;

    /// <summary>已忽略。</summary>
    public const int Ignore = 2;
}
