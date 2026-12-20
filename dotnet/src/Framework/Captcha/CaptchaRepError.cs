namespace Yudao.Framework.Captcha;

/// <summary>
/// AJ RepCodeEnum 的失败响应：repCode 与 repMsg。
/// </summary>
public sealed class CaptchaRepError
{
    public CaptchaRepError(string repCode, string repMsg)
    {
        RepCode = repCode;
        RepMsg = repMsg;
    }

    public string RepCode { get; }

    public string RepMsg { get; }

    /// <summary>
    /// 「{field}不能为空」（RepCodeEnum.NULL_ERROR，0011）。
    /// </summary>
    public static CaptchaRepError Blank(string field) => new("0011", field + "不能为空");

    internal static CaptchaRepError Invalid() => new("6110", CaptchaEngine.CaptchaInvalid);

    internal static CaptchaRepError Coordinate() => new("6111", "验证失败");

    internal static CaptchaRepError Failed() => new("6112", "获取验证码失败,请联系管理员");

    internal static CaptchaRepError Error(string message) => new("0001", message);
}
