namespace Yudao.Module.System.Enums;

/// <summary>
/// 登录结果，对应 Java LoginResultEnum。
/// </summary>
public static class LoginResult
{
    /// <summary>成功。</summary>
    public const int Success = 0;

    /// <summary>账号或密码不正确。</summary>
    public const int BadCredentials = 10;

    /// <summary>用户被禁用。</summary>
    public const int UserDisabled = 20;

    /// <summary>图片验证码不存在。</summary>
    public const int CaptchaNotFound = 30;

    /// <summary>图片验证码不正确。</summary>
    public const int CaptchaCodeError = 31;
}
