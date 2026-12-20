namespace Yudao.Module.Infra.Enums;

/// <summary>
/// 任务日志的状态，对应 Java JobLogStatusEnum。
/// </summary>
public static class JobLogStatus
{
    /// <summary>运行中。</summary>
    public const int Running = 0;

    /// <summary>成功。</summary>
    public const int Success = 1;

    /// <summary>失败。</summary>
    public const int Failure = 2;
}
