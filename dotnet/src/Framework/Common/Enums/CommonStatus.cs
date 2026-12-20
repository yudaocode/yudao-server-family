namespace Yudao.Framework.Common.Enums;

/// <summary>
/// 通用状态，对应 Java CommonStatusEnum。
/// </summary>
public static class CommonStatus
{
    /// <summary>开启。</summary>
    public const int Enable = 0;

    /// <summary>关闭。</summary>
    public const int Disable = 1;

    /// <summary>全部取值（@InEnum(CommonStatusEnum.class)）。</summary>
    public static readonly int[] Values = [Enable, Disable];
}
