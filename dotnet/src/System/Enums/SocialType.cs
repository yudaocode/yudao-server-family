namespace Yudao.Module.System.Enums;

/// <summary>
/// 社交平台的类型，对应 Java SocialTypeEnum。
/// </summary>
public static class SocialType
{
    /// <summary>Gitee。</summary>
    public const int Gitee = 10;

    /// <summary>钉钉。</summary>
    public const int Dingtalk = 20;

    /// <summary>企业微信。</summary>
    public const int WechatEnterprise = 30;

    /// <summary>微信公众平台（移动端 H5）。</summary>
    public const int WechatMp = 31;

    /// <summary>微信开放平台（网站应用）。</summary>
    public const int WechatOpen = 32;

    /// <summary>微信小程序。</summary>
    public const int WechatMiniProgram = 34;

    /// <summary>支付宝小程序。</summary>
    public const int AlipayMiniProgram = 40;

    /// <summary>QQ。</summary>
    public const int Qq = 50;

    /// <summary>微博。</summary>
    public const int Weibo = 60;

    /// <summary>全部取值（AuthLoginReqVO.socialType 的 @InEnum）。</summary>
    public static readonly int[] Values = [Gitee, Dingtalk, WechatEnterprise, WechatMp, WechatOpen, WechatMiniProgram, AlipayMiniProgram, Qq, Weibo];
}
