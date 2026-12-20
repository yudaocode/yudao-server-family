namespace Yudao.Module.System.Enums;

/// <summary>
/// 短信的发送状态，对应 Java SmsSendStatusEnum。
/// </summary>
public static class SmsSendStatus
{
    /// <summary>初始化。</summary>
    public const int Init = 0;

    /// <summary>发送成功。</summary>
    public const int Success = 10;

    /// <summary>发送失败。</summary>
    public const int Failure = 20;

    /// <summary>不发送。</summary>
    public const int Ignore = 30;
}
