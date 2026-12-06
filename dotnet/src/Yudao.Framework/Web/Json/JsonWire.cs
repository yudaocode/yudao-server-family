using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using Yudao.Framework.Time;

namespace Yudao.Framework.Web.Json;

/// <summary>
/// 统一的响应线格式（根规范第 4 节）：camelCase，空值输出 null，long 按 JS 安全整数边界输出数字或字符串，
/// 时间输出配置时区下的毫秒时间戳。各 DTO 不各写一套。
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
