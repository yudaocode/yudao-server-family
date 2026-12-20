using System.Globalization;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;

namespace Yudao.Framework.Web.Json;

/// <summary>
/// 统一的响应线格式（根规范第 4 节）：camelCase，空值输出 null，long 按 JS 安全整数边界输出数字或字符串，
/// 时间（DateTime，对应 LocalDateTime）输出配置时区下的毫秒时间戳，日期（DateOnly，对应 LocalDate）输出 <c>[年,月,日]</c>。各 DTO 不各写一套。
/// </summary>
public static class JsonWire
{
    /// <summary>
    /// JS 安全整数上限（2^53 - 1）。严格落在 (-MaxSafe, MaxSafe) 开区间内的 long 输出数字，其余输出字符串。
    /// </summary>
    public const long MaxSafeInteger = 9007199254740991L;

    public static void Configure(JsonSerializerOptions options, AppClock clock)
    {
        options.PropertyNamingPolicy = JsonNamingPolicy.CamelCase;
        options.DictionaryKeyPolicy = null;
        options.DefaultIgnoreCondition = JsonIgnoreCondition.Never;
        options.Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping;
        options.NumberHandling = JsonNumberHandling.Strict;
        options.Converters.Add(new JavaLongConverter());
        options.Converters.Add(new JavaDateTimeConverter(clock));
        options.Converters.Add(new JavaLocalDateConverter());
        options.Converters.Add(new JavaNullableLocalDateConverter());
    }

    public static JsonSerializerOptions Create(AppClock clock)
    {
        var options = new JsonSerializerOptions(JsonSerializerDefaults.Web);
        Configure(options, clock);
        return options;
    }

    public static bool IsSafe(long value) => value > -MaxSafeInteger && value < MaxSafeInteger;
}

/// <summary>
/// long：(-2^53+1, 2^53-1) 开区间内输出数字，等于边界或超出时输出字符串（yudao NumberSerializer）。读取接受数字或数字字符串。
/// </summary>
public sealed class JavaLongConverter : JsonConverter<long>
{
    public override long Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options) =>
        reader.TokenType == JsonTokenType.String
            ? long.Parse(reader.GetString()!, System.Globalization.CultureInfo.InvariantCulture)
            : reader.GetInt64();

    public override void Write(Utf8JsonWriter writer, long value, JsonSerializerOptions options)
    {
        if (JsonWire.IsSafe(value))
        {
            writer.WriteNumberValue(value);
        }
        else
        {
            writer.WriteStringValue(value.ToString(System.Globalization.CultureInfo.InvariantCulture));
        }
    }
}

/// <summary>
/// DateTime（配置时区的墙上时间）输出毫秒时间戳，对应 yudao 对 LocalDateTime 的 TimestampLocalDateTimeSerializer。
/// </summary>
public sealed class JavaDateTimeConverter(AppClock clock) : JsonConverter<DateTime>
{
    public override DateTime Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options) =>
        clock.FromEpochMilli(reader.GetInt64());

    public override void Write(Utf8JsonWriter writer, DateTime value, JsonSerializerOptions options) =>
        writer.WriteNumberValue(clock.ToEpochMilli(value));
}

/// <summary>
/// LocalDate（<c>DateOnly</c>）对应 yudao 注册的 jsr310 <c>LocalDateSerializer</c> / <c>LocalDateDeserializer</c>：输出整数数组
/// <c>[年,月,日]</c>，与时区无关。读取接受同样的数组、<c>yyyy-MM-dd</c>（按 Java String#trim）、第 11 位为 <c>T</c> 的 ISO 本地日期时间
/// 取日期部分（以 <c>Z</c> 结尾时去掉 <c>Z</c> 再解析）、整数按纪元日；其它输入抛 <see cref="JsonException"/>。
/// </summary>
public sealed partial class JavaLocalDateConverter : JsonConverter<DateOnly>
{
    private static readonly int UnixEpochDay = new DateOnly(1970, 1, 1).DayNumber;

    public override DateOnly Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options) =>
        ReadValue(ref reader) ?? throw new JsonException("LocalDate 不能为空串");

    public override void Write(Utf8JsonWriter writer, DateOnly value, JsonSerializerOptions options)
    {
        writer.WriteStartArray();
        writer.WriteNumberValue(value.Year);
        writer.WriteNumberValue(value.Month);
        writer.WriteNumberValue(value.Day);
        writer.WriteEndArray();
    }

    /// <summary>空白字符串得到 null（Jackson 宽松模式的空串）。</summary>
    internal static DateOnly? ReadValue(ref Utf8JsonReader reader)
    {
        switch (reader.TokenType)
        {
            case JsonTokenType.String:
                return Parse(reader.GetString()!);
            case JsonTokenType.Number when reader.TryGetInt64(out var epochDay) && TryFromEpochDay(epochDay, out var fromEpoch):
                return fromEpoch;
            case JsonTokenType.StartArray:
                var parts = new int[3];
                for (var i = 0; i < 3; i++)
                {
                    if (!reader.Read() || reader.TokenType != JsonTokenType.Number || !reader.TryGetInt32(out parts[i]))
                    {
                        throw new JsonException("LocalDate 数组应为 [年,月,日]");
                    }
                }
                if (!reader.Read() || reader.TokenType != JsonTokenType.EndArray)
                {
                    throw new JsonException("LocalDate 数组应为 [年,月,日]");
                }
                try
                {
                    return new DateOnly(parts[0], parts[1], parts[2]);
                }
                catch (ArgumentOutOfRangeException e)
                {
                    throw new JsonException("LocalDate 数组不是有效日期", e);
                }
            default:
                throw new JsonException("LocalDate 应为 [年,月,日]、yyyy-MM-dd 或纪元日");
        }
    }

    private static DateOnly? Parse(string text)
    {
        text = StringUtils.Trim(text);
        if (text.Length == 0)
        {
            return null;
        }
        return TryParseText(text, out var date) ? date : throw new JsonException("LocalDate 不是 yyyy-MM-dd 或 ISO 日期时间");
    }

    /// <summary>
    /// 已按 Java String#trim 去空白的非空文本（Jackson 2.21.4 LocalDateDeserializer#_fromString）：第 11 位为 <c>T</c> 时去掉末尾的一个
    /// <c>Z</c>，按 JDK 17 <c>ISO_LOCAL_DATE_TIME</c> 解析后取日期部分（<see cref="TryParseIsoLocalDateTime"/>）；其余按 <c>yyyy-MM-dd</c>。
    /// 与 Java 实跑探针（nodejs <c>local-date-java-probe.tsv</c>）逐条对照见单测 <c>JavaLocalDateConverterTests</c>。
    /// </summary>
    internal static bool TryParseText(string text, out DateOnly date)
    {
        if (text.Length > 10 && text[10] == 'T')
        {
            var local = text.EndsWith('Z') ? text[..^1] : text;
            if (TryParseIsoLocalDateTime(local, out var value))
            {
                date = DateOnly.FromDateTime(value);
                return true;
            }
            date = default;
            return false;
        }
        return DateOnly.TryParseExact(text, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out date);
    }

    /// <summary>
    /// JDK 17 <c>DateTimeFormatter.ISO_LOCAL_DATE_TIME</c>（STRICT）：<c>yyyy-MM-dd'T'HH:mm</c>，可接 <c>:ss</c>，秒之后可接小数点与 0～9 位
    /// 小数（小数点后可以没有数字，第 10 位起整体失败）；时 0～23、分秒 0～59，日期须有效；分隔的 <c>T</c> 不区分大小写（该格式
    /// <c>parseCaseInsensitive</c>，查询参数的 <c>LocalDateTime</c> 照此接受小写 t；Jackson 的 LocalDate 只在第 11 位为大写 T 时才走到这里）。
    /// .NET 的时间只到 100 纳秒，第 8、9 位小数截掉；年份只认 4 位的 0001～9999（Java 还接受 0000，纯日期另接受带符号的更宽年份：请求体
    /// LocalDate 见 dotnet/AGENTS.md 第 13 节「代码生成的差异」生成的 C# 类型一条，查询参数见同节分页查询条件一条）。
    /// </summary>
    internal static bool TryParseIsoLocalDateTime(string text, out DateTime value)
    {
        value = default;
        var match = IsoLocalDateTime().Match(text);
        if (!match.Success)
        {
            return false;
        }
        int Part(int group) => int.Parse(match.Groups[group].ValueSpan, NumberStyles.None, CultureInfo.InvariantCulture);
        var (year, month, day, hour, minute) = (Part(1), Part(2), Part(3), Part(4), Part(5));
        var second = match.Groups[6].Success ? Part(6) : 0;
        if (year < 1 || month is < 1 or > 12 || day < 1 || day > DateTime.DaysInMonth(year, month) || hour > 23 || minute > 59 || second > 59)
        {
            return false;
        }
        var fraction = match.Groups[7].Value;
        var ticks = fraction.Length == 0 ? 0 : long.Parse(fraction.PadRight(7, '0').AsSpan(0, 7), NumberStyles.None, CultureInfo.InvariantCulture);
        value = new DateTime(year, month, day, hour, minute, second, DateTimeKind.Unspecified).AddTicks(ticks);
        return true;
    }

    [GeneratedRegex(@"\A([0-9]{4})-([0-9]{2})-([0-9]{2})[Tt]([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]{0,9}))?)?\z", RegexOptions.CultureInvariant)]
    private static partial Regex IsoLocalDateTime();

    /// <summary>纪元日（LocalDate.ofEpochDay）落在 .NET 日期范围内时换算。</summary>
    internal static bool TryFromEpochDay(long epochDay, out DateOnly date)
    {
        if (epochDay >= DateOnly.MinValue.DayNumber - UnixEpochDay && epochDay <= DateOnly.MaxValue.DayNumber - UnixEpochDay)
        {
            date = DateOnly.FromDayNumber((int)(epochDay + UnixEpochDay));
            return true;
        }
        date = default;
        return false;
    }
}

/// <summary><c>DateOnly?</c>：JSON null 与空白字符串为 null，其余同 <see cref="JavaLocalDateConverter"/>。</summary>
public sealed class JavaNullableLocalDateConverter : JsonConverter<DateOnly?>
{
    private static readonly JavaLocalDateConverter Inner = new();

    public override DateOnly? Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options) =>
        JavaLocalDateConverter.ReadValue(ref reader);

    public override void Write(Utf8JsonWriter writer, DateOnly? value, JsonSerializerOptions options)
    {
        if (value is { } date)
        {
            Inner.Write(writer, date, options);
        }
        else
        {
            writer.WriteNullValue();
        }
    }
}
