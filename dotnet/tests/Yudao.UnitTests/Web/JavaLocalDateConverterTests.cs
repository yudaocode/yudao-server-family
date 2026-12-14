using System.Text.Json;
using Xunit;
using Yudao.Framework.Time;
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

    [Fact]
    public void BlankRequiredFails() =>
        Assert.Throws<JsonException>(() => JsonSerializer.Deserialize<Sample>("""{"required":""}""", Options("UTC")));
}
