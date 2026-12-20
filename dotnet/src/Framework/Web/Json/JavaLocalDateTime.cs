using System.Globalization;
using System.Text.RegularExpressions;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Web.Json;

/// <summary>
/// 请求体 LocalDateTime 字段的文本解析，复刻 yudao <c>TimestampLocalDateTimeDeserializer</c>（参照 Go <c>web.parseLocalDateTime</c>）：
/// <list type="number">
/// <item>Hutool StrUtil.isBlank 为 null；否则按 Java String#trim。</item>
/// <item><c>-?\d+</c>（ASCII 数字）按毫秒时间戳，换算为配置时区的墙上时间。</item>
/// <item>含大写 <c>T</c> 按 ISO_DATE_TIME：<c>yyyy-MM-ddTHH:mm[:ss[.1~9 位小数]]</c>，可带 <c>Z</c> 或 <c>±HH:mm[:ss]</c> 偏移；
/// 带偏移时先换成时刻，再换算为配置时区的墙上时间。</item>
/// <item>其它按 Hutool DateUtil.parse 的常用格式子集：<c>yyyy-MM-dd HH:mm:ss</c>、<c>yyyy-MM-dd HH:mm</c>、<c>yyyy-MM-dd</c>、
/// <c>yyyy/MM/dd HH:mm:ss</c>、<c>yyyy/MM/dd</c>。</item>
/// </list>
/// 解析失败（含 Long 溢出、日期越界）在 Java 中包成 JsonMappingException，由 GlobalExceptionHandler 按系统异常处理，这里同样抛
/// <see cref="InvalidOperationException"/>。日志只记字段路径，不带原值。
/// </summary>
internal static partial class JavaLocalDateTime
{
    private static readonly string[] HutoolFormats =
    [
        "yyyy-MM-dd HH:mm:ss",
        "yyyy-MM-dd HH:mm",
        "yyyy-MM-dd",
        "yyyy/MM/dd HH:mm:ss",
        "yyyy/MM/dd",
    ];

    [GeneratedRegex("^-?[0-9]+$", RegexOptions.CultureInvariant)]
    private static partial Regex TimestampPattern();

    [GeneratedRegex(
        "^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\\.([0-9]{1,9}))?)?(?:([Zz])|([+-])([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?)?$",
        RegexOptions.CultureInvariant)]
    private static partial Regex IsoDateTimePattern();

    internal static DateTime? Parse(string? text, TimeZoneInfo timeZone, string path)
    {
        if (StringUtils.IsBlank(text))
        {
            return null;
        }
        text = StringUtils.Trim(text!);
        if (TimestampPattern().IsMatch(text))
        {
            if (!long.TryParse(text, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var millis)
                || millis < MinEpochMilli || millis > MaxEpochMilli)
            {
                throw Invalid(path);
            }
            var utc = DateTimeOffset.FromUnixTimeMilliseconds(millis).UtcDateTime;
            return DateTime.SpecifyKind(TimeZoneInfo.ConvertTimeFromUtc(utc, timeZone), DateTimeKind.Unspecified);
        }
        if (text.Contains('T', StringComparison.Ordinal))
        {
            return ParseIso(text, timeZone, path);
        }
        if (DateTime.TryParseExact(text, HutoolFormats, CultureInfo.InvariantCulture, DateTimeStyles.None, out var parsed))
        {
            return DateTime.SpecifyKind(parsed, DateTimeKind.Unspecified);
        }
        throw Invalid(path);
    }

    private static readonly long MinEpochMilli = DateTimeOffset.MinValue.ToUnixTimeMilliseconds();
    private static readonly long MaxEpochMilli = DateTimeOffset.MaxValue.ToUnixTimeMilliseconds();

    private static DateTime ParseIso(string text, TimeZoneInfo timeZone, string path)
    {
        var match = IsoDateTimePattern().Match(text);
        if (!match.Success)
        {
            throw Invalid(path);
        }
        int Group(int index) => match.Groups[index].Success
            ? int.Parse(match.Groups[index].ValueSpan, NumberStyles.None, CultureInfo.InvariantCulture)
            : 0;
        DateTime local;
        try
        {
            local = new DateTime(Group(1), Group(2), Group(3), Group(4), Group(5), Group(6), DateTimeKind.Unspecified);
        }
        catch (ArgumentOutOfRangeException)
        {
            throw Invalid(path);
        }
        if (match.Groups[7].Success)
        {
            // 纳秒精度截到 .NET 的 100 纳秒刻度
            var fraction = match.Groups[7].Value.PadRight(9, '0');
            local = local.AddTicks(long.Parse(fraction, CultureInfo.InvariantCulture) / 100);
        }
        TimeSpan offset;
        if (match.Groups[8].Success)
        {
            offset = TimeSpan.Zero;
        }
        else if (match.Groups[9].Success)
        {
            var hours = Group(10);
            var minutes = Group(11);
            var seconds = Group(12);
            // ZoneOffset 上限 ±18:00，分秒 0~59
            if (hours > 18 || minutes > 59 || seconds > 59 || (hours == 18 && (minutes > 0 || seconds > 0)))
            {
                throw Invalid(path);
            }
            offset = new TimeSpan(hours, minutes, seconds);
            if (match.Groups[9].Value == "-")
            {
                offset = offset.Negate();
            }
        }
        else
        {
            return local;
        }
        DateTime utc;
        try
        {
            utc = DateTime.SpecifyKind(local - offset, DateTimeKind.Utc);
        }
        catch (ArgumentOutOfRangeException)
        {
            throw Invalid(path);
        }
        return DateTime.SpecifyKind(TimeZoneInfo.ConvertTimeFromUtc(utc, timeZone), DateTimeKind.Unspecified);
    }

    private static InvalidOperationException Invalid(string path) =>
        new($"请求体字段 {path} 不是可解析的时间");
}
