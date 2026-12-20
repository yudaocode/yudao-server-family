namespace Yudao.Module.Infra.Enums;

/// <summary>
/// 任务的状态，对应 Java JobStatusEnum。
/// </summary>
public static class JobStatus
{
    /// <summary>初始化中。</summary>
    public const int Init = 0;

    /// <summary>开启。</summary>
    public const int Normal = 1;

    /// <summary>暂停。</summary>
    public const int Stop = 2;
}
