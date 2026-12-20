namespace Yudao.Framework.Common.Enums;

/// <summary>
/// 终端，对应 Java TerminalEnum。
/// </summary>
public static class Terminal
{
    /// <summary>未知（目的：在无法解析到 terminal 时，使用它）。</summary>
    public const int Unknown = 0;

    /// <summary>微信小程序。</summary>
    public const int WechatMiniProgram = 10;

    /// <summary>微信公众号。</summary>
    public const int WechatWap = 11;

    /// <summary>H5 网页。</summary>
    public const int H5 = 20;

    /// <summary>手机 App。</summary>
    public const int App = 31;
}
