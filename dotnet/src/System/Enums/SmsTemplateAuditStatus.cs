namespace Yudao.Module.System.Enums;

/// <summary>
/// 渠道侧短信模板的审核状态，对应 Java SmsTemplateAuditStatusEnum。
/// </summary>
public static class SmsTemplateAuditStatus
{
    /// <summary>审核中。</summary>
    public const int Checking = 1;

    /// <summary>审核通过。</summary>
    public const int Success = 2;

    /// <summary>审核不通过。</summary>
    public const int Fail = 3;
}
