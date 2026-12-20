namespace Yudao.Module.System.Enums;

/// <summary>
/// 验证码发送场景与对应的短信模板编码，对应 Java SmsSceneEnum。
/// </summary>
public static class SmsScene
{
    /// <summary>会员用户 - 手机号登陆。</summary>
    public const int MemberLogin = 1;

    /// <summary>会员用户 - 修改手机。</summary>
    public const int MemberUpdateMobile = 2;

    /// <summary>会员用户 - 修改密码。</summary>
    public const int MemberUpdatePassword = 3;

    /// <summary>会员用户 - 忘记密码。</summary>
    public const int MemberResetPassword = 4;

    /// <summary>会员用户 - 手机号注册。</summary>
    public const int MemberRegister = 5;

    /// <summary>后台用户 - 手机号登录。</summary>
    public const int AdminMemberLogin = 21;

    /// <summary>后台用户 - 手机号注册。</summary>
    public const int AdminMemberRegister = 22;

    /// <summary>后台用户 - 忘记密码。</summary>
    public const int AdminMemberResetPassword = 23;

    /// <summary>场景对应的短信模板编码。</summary>
    public static readonly IReadOnlyDictionary<int, string> TemplateCodes = new Dictionary<int, string>
    {
        [MemberLogin] = "user-sms-login",
        [MemberUpdateMobile] = "user-update-mobile",
        [MemberUpdatePassword] = "user-update-password",
        [MemberResetPassword] = "user-reset-password",
        [MemberRegister] = "user-sms-register",
        [AdminMemberLogin] = "admin-sms-login",
        [AdminMemberRegister] = "admin-sms-register",
        [AdminMemberResetPassword] = "admin-reset-password",
    };
}
