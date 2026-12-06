namespace Yudao.Framework.Captcha;

/// <summary>
/// get 的结果，对应 AJ repData 中有值的字段。
/// </summary>
public sealed class CaptchaGenerated
{
    /// <summary>
    /// 底图的 Base64（blockPuzzle 为 JPG，其余为 PNG）。
    /// </summary>
    public required string OriginalImageBase64 { get; init; }

    /// <summary>
    /// 滑块图的 PNG Base64，只有 blockPuzzle 有值。
    /// </summary>
    public string? JigsawImageBase64 { get; init; }

    /// <summary>
    /// 需要点选的文字，只有 clickWord 有值。
    /// </summary>
    public IReadOnlyList<string>? WordList { get; init; }

    public required string Token { get; init; }

    public required string SecretKey { get; init; }
}
