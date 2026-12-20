using System.Text.Json;
using Xunit;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Web.Json;

namespace Yudao.UnitTests.Web;

/// <summary>
/// LocalDate（DateOnly）的响应线格式：同固定 Java（yudao 注册的 jsr310 LocalDateSerializer）在 Asia/Shanghai 与 UTC 下都输出 [2000,1,2]；
/// LocalDateTime（DateTime）仍按配置时区输出毫秒时间戳。读取按 LocalDateDeserializer 的数组、ISO 日期、ISO 日期时间与纪元日。
/// </summary>
public class JavaLocalDateConverterTests
{
    public sealed class Sample
    {
        public DateOnly? Date { get; set; }

        public DateOnly Required { get; set; }

        public DateTime? Time { get; set; }
    }

    private static JsonSerializerOptions Options(string zone) =>
        JsonWire.Create(new AppClock(TimeZoneInfo.FindSystemTimeZoneById(zone)));

    [Theory]
    [InlineData("Asia/Shanghai", 946742400000L)]
    [InlineData("UTC", 946771200000L)]
    public void DateIsArrayInEveryZone(string zone, long millis)
    {
        var sample = new Sample { Date = new DateOnly(2000, 1, 2), Required = new DateOnly(2000, 1, 2), Time = new DateTime(2000, 1, 2) };
        Assert.Equal($$"""{"date":[2000,1,2],"required":[2000,1,2],"time":{{millis}}}""", JsonSerializer.Serialize(sample, Options(zone)));
    }

    [Fact]
    public void NullDate() =>
        Assert.Equal("""{"date":null,"required":[1,1,1],"time":null}""", JsonSerializer.Serialize(new Sample(), Options("UTC")));

    [Theory]
    [InlineData("[2000,1,2]")]
    [InlineData("\"2000-01-02\"")]
    [InlineData("\" 2000-01-02\\t\"")]
    [InlineData("\"2000-01-02T23:59:59\"")]
    [InlineData("\"2000-01-02T08:30\"")]
    [InlineData("\"2000-01-02T00:00:00.123\"")]
    [InlineData("\"2000-01-02T23:00:00Z\"")]
    [InlineData("10958")]
    public void ReadDate(string value)
    {
        var sample = JsonSerializer.Deserialize<Sample>($$"""{"date":{{value}},"required":{{value}}}""", Options("Asia/Shanghai"))!;
        Assert.Equal(new DateOnly(2000, 1, 2), sample.Date);
        Assert.Equal(new DateOnly(2000, 1, 2), sample.Required);
    }

    [Theory]
    [InlineData("null")]
    [InlineData("\"\"")]
    [InlineData("\"   \"")]
    public void BlankIsNull(string value) =>
        Assert.Null(JsonSerializer.Deserialize<Sample>($$"""{"date":{{value}}}""", Options("UTC"))!.Date);

    [Theory]
    [InlineData("\"2000/01/02\"")]
    [InlineData("\"2000-02-30\"")]
    [InlineData("\"2000-01-02T25:00\"")]
    [InlineData("[2000,1]")]
    [InlineData("[2000,1,2,3]")]
    [InlineData("[2000,13,1]")]
    [InlineData("[\"2000\",1,2]")]
    [InlineData("1.5")]
    [InlineData("true")]
    [InlineData("{}")]
    [InlineData("99999999999")]
    public void Unparsable(string value) =>
        Assert.Throws<JsonException>(() => JsonSerializer.Deserialize<Sample>($$"""{"date":{{value}}}""", Options("UTC")));

    /// <summary>
    /// 第 11 位为 T 的字符串逐条对照 Java 实跑（Jackson 2.21.4 + JDK 17，nodejs <c>src/framework/web/testdata/local-date-java-probe.tsv</c>
    /// 第 9～14、41～58、63、64 行）：去掉末尾一个 Z 后按 ISO_LOCAL_DATE_TIME，秒与小数都可省略，小数点后 0～9 位（9 位通过、10 位失败），
    /// 时分秒越界、无效日期、偏移、小写 t/z 失败。8 位小数（探针没有单列）在 0～9 位之内，同样通过；全角数字按 JDK DecimalStyle.STANDARD
    /// 只认 ASCII 数字（探针没有单列，按源码）。
    /// </summary>
    [Theory]
    [InlineData("2000-01-02T00:00:00", true)]
    [InlineData("2000-01-02T10:20:30", true)]
    [InlineData("2000-01-02T10:20:30.123", true)]
    [InlineData("2000-01-02T23:00:00Z", true)]
    [InlineData("2000-01-02T16:00:00.000Z", true)]
    [InlineData("2000-01-02T00:00:00+08:00", false)]
    [InlineData("2000-01-02T", false)]
    [InlineData("2000-01-02t00:00:00", false)]
    [InlineData("2000-01-02Z", false)]
    [InlineData("2000-01-02T10:20Z", true)]
    [InlineData("2000-01-02T10:20:30.Z", true)]
    [InlineData("2000-01-02T10:20:30.123456789Z", true)]
    [InlineData("2000-01-02T10:20:30.1234567891Z", false)]
    [InlineData("2000-01-02T10:20", true)]
    [InlineData("2000-01-02T10:20:30.", true)]
    [InlineData("2000-01-02T10:20:30.12345678", true)]
    [InlineData("2000-01-02T10:20:30.123456789", true)]
    [InlineData("2000-01-02T10:20:30.1234567891", false)]
    [InlineData("2000-01-02T24:00:00", false)]
    [InlineData("2000-01-02T24:00:00Z", false)]
    [InlineData("2000-01-02T23:59:60Z", false)]
    [InlineData("2000-01-02T25:00:00Z", false)]
    [InlineData("2000-02-30T00:00:00Z", false)]
    [InlineData("2000-02-30T00:00:00", false)]
    [InlineData("2000-01-02T00:00:00z", false)]
    [InlineData(" 2000-01-02T00:00:00 ", true)]
    [InlineData("2000-01-02T00:00:00+00:00Z", false)]
    [InlineData("2000-01-02TZ", false)]
    [InlineData("2000-01-02T１0:20", false)]
    public void IsoDateTimeStringsMatchJavaProbe(string text, bool ok)
    {
        var json = $$"""{"date":{{JsonSerializer.Serialize(text)}}}""";
        if (ok)
        {
            Assert.Equal(new DateOnly(2000, 1, 2), JsonSerializer.Deserialize<Sample>(json, Options("UTC"))!.Date);
        }
        else
        {
            Assert.Throws<JsonException>(() => JsonSerializer.Deserialize<Sample>(json, Options("UTC")));
        }
    }

    /// <summary>ISO_LOCAL_DATE_TIME 的小数：第 8、9 位截到 100 纳秒，小数点后没有数字为 0。</summary>
    [Theory]
    [InlineData("2000-01-02T10:20:30.123456789", 1234567L)]
    [InlineData("2000-01-02T10:20:30.12", 1200000L)]
    [InlineData("2000-01-02T10:20:30.", 0L)]
    [InlineData("2000-01-02T10:20", 0L)]
    public void IsoLocalDateTimeFraction(string text, long ticks)
    {
        Assert.True(JavaLocalDateConverter.TryParseIsoLocalDateTime(text, out var value));
        Assert.Equal(ticks, value.Ticks % TimeSpan.TicksPerSecond);
    }

    [Fact]
    public void BlankRequiredFails() =>
        Assert.Throws<JsonException>(() => JsonSerializer.Deserialize<Sample>("""{"required":""}""", Options("UTC")));
}
