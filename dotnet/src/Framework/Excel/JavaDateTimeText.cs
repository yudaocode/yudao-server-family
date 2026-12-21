using System.Globalization;

namespace Yudao.Framework.Excel;

/// <summary>
/// 导出日期单元格用到的两个 Java 语义：<c>LocalDateTime#toString</c>（只用来算列宽）与 POI <c>DateUtil#getExcelDate</c>（1900 日期系统的序列值）。
/// 数据库读出的 <see cref="DateTime"/> 没有时区，各字段直接取，不做时区转换。
/// </summary>
internal static class JavaDateTimeText
{
    private const double NanosPerDay = 86_400_000_000_000.0;

    private static readonly DateTime SerialEpoch = new(1899, 12, 30, 0, 0, 0, DateTimeKind.Unspecified);

    /// <summary>
    /// <c>LocalDateTime#toString</c>：秒与纳秒都为 0 时省略秒（<c>2024-01-05T10:00</c>），有纳秒时按 3、6、9 位输出。
    /// </summary>
    public static string ToLocalDateTimeString(DateTime value)
    {
        var text = value.ToString("yyyy-MM-dd'T'HH:mm", CultureInfo.InvariantCulture);
        var nanos = (int)(value.Ticks % TimeSpan.TicksPerSecond) * 100;
        if (value.Second == 0 && nanos == 0)
        {
            return text;
        }
        text += ":" + value.Second.ToString("00", CultureInfo.InvariantCulture);
        if (nanos == 0)
        {
            return text;
        }
        if (nanos % 1_000_000 == 0)
        {
            return text + "." + (nanos / 1_000_000).ToString("000", CultureInfo.InvariantCulture);
        }
        if (nanos % 1_000 == 0)
        {
            return text + "." + (nanos / 1_000).ToString("000000", CultureInfo.InvariantCulture);
        }
        return text + "." + nanos.ToString("000000000", CultureInfo.InvariantCulture);
    }

    /// <summary>
    /// 序列值：整数天为距 1899-12-30 的天数，小数为当天已过的纳秒除以一天的纳秒数。
    /// </summary>
    public static double ToExcelSerial(DateTime value)
    {
        var days = (value.Date - SerialEpoch).Days;
        var nanosOfDay = value.TimeOfDay.Ticks * 100;
        return days + nanosOfDay / NanosPerDay;
    }

    /// <summary>序列值的十进制文字：最短往返（.NET Core 3.0 起 <c>R</c> 即最短往返），与 Java <c>Double#toString</c> 的数字一致。</summary>
    public static string ToExcelSerialText(DateTime value) =>
        ToExcelSerial(value).ToString("R", CultureInfo.InvariantCulture);
}
