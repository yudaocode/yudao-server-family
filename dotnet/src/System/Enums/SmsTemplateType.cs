namespace Yudao.Module.System.Enums;

/// <summary>
/// 短信模板的类型，对应 Java SmsTemplateTypeEnum。
/// </summary>
public static class SmsTemplateType
{
    /// <summary>验证码。</summary>
    public const int VerificationCode = 1;

    /// <summary>通知。</summary>
    public const int Notice = 2;

    /// <summary>营销。</summary>
    public const int Promotion = 3;
}
