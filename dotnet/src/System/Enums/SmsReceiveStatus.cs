namespace Yudao.Module.System.Enums;

/// <summary>
/// 短信的接收状态，对应 Java SmsReceiveStatusEnum。
/// </summary>
public static class SmsReceiveStatus
{
    /// <summary>初始化。</summary>
    public const int Init = 0;

    /// <summary>接收成功。</summary>
    public const int Success = 10;

    /// <summary>接收失败。</summary>
    public const int Failure = 20;
}
