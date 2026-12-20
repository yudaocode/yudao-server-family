namespace Yudao.Framework.Ip;

/// <summary>
/// 地区类型，对应 Java AreaTypeEnum（全球为 0，不在枚举里）。
/// </summary>
public static class AreaType
{
    /// <summary>国家。</summary>
    public const int Country = 1;

    /// <summary>省份。</summary>
    public const int Province = 2;

    /// <summary>城市。</summary>
    public const int City = 3;

    /// <summary>地区（县、镇、区等）。</summary>
    public const int District = 4;

    /// <summary>取值个数（国家、省份、城市、地区）。</summary>
    internal const int Count = 4;
}
