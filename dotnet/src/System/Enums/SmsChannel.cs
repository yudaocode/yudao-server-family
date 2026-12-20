namespace Yudao.Module.System.Enums;

/// <summary>
/// 短信渠道的编码，对应 Java SmsChannelEnum。
/// </summary>
public static class SmsChannel
{
    /// <summary>调试（钉钉）。</summary>
    public const string DebugDingTalk = "DEBUG_DING_TALK";

    /// <summary>阿里云。</summary>
    public const string Aliyun = "ALIYUN";

    /// <summary>腾讯云。</summary>
    public const string Tencent = "TENCENT";

    /// <summary>华为云。</summary>
    public const string Huawei = "HUAWEI";

    /// <summary>七牛云。</summary>
    public const string Qiniu = "QINIU";

    /// <summary>是否为已知的渠道编码。</summary>
    public static bool IsKnown(string? code) => code is DebugDingTalk or Aliyun or Tencent or Huawei or Qiniu;
}
