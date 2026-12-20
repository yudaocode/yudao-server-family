namespace Yudao.Framework.Captcha;

/// <summary>
/// 验证码类型，对应前端 captchaType 与 aj.captcha.type。
/// </summary>
public enum CaptchaType
{
    BlockPuzzle,
    ClickWord,
    PictureWord,
}

/// <summary>
/// 验证码类型与 Java 名称（blockPuzzle、clickWord、pictureWord）的互转。
/// </summary>
public static class CaptchaTypes
{
    /// <summary>
    /// 只接受三种单一类型的精确名称（区分大小写，一次部署配置一种）。
    /// </summary>
    public static bool TryParse(string? value, out CaptchaType type)
    {
        switch (value)
        {
            case "blockPuzzle":
                type = CaptchaType.BlockPuzzle;
                return true;
            case "clickWord":
                type = CaptchaType.ClickWord;
                return true;
            case "pictureWord":
                type = CaptchaType.PictureWord;
                return true;
            default:
                type = default;
                return false;
        }
    }

    public static string ToJavaName(CaptchaType type) => type switch
    {
        CaptchaType.BlockPuzzle => "blockPuzzle",
        CaptchaType.ClickWord => "clickWord",
        CaptchaType.PictureWord => "pictureWord",
        _ => throw new ArgumentOutOfRangeException(nameof(type), type, "未知的验证码类型"),
    };
}
