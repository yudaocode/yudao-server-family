namespace Yudao.Module.System.Enums;

/// <summary>
/// 扫码登录的二维码状态，对应 Java AuthQrcodeStatusEnum。
/// </summary>
public static class AuthQrcodeStatus
{
    /// <summary>等待扫码确认。</summary>
    public const int Waiting = 0;

    /// <summary>已确认。</summary>
    public const int Confirmed = 1;
}
