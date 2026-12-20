namespace Yudao.Module.System.Enums;

/// <summary>
/// 登录日志的类型（login_log.log_type 为 bigint），对应 Java LoginLogTypeEnum。
/// </summary>
public static class LoginLogType
{
    /// <summary>使用账号登录。</summary>
    public const long LoginUsername = 100;

    /// <summary>使用社交登录。</summary>
    public const long LoginSocial = 101;

    /// <summary>使用手机登陆。</summary>
    public const long LoginMobile = 103;

    /// <summary>使用短信登陆。</summary>
    public const long LoginSms = 104;

    /// <summary>使用扫码登录。</summary>
    public const long LoginQrcode = 105;

    /// <summary>自己主动登出。</summary>
    public const long LogoutSelf = 200;

    /// <summary>强制退出（管理端删除令牌）。</summary>
    public const long LogoutDelete = 202;
}
