using System.Text;
using Xunit;
using Yudao.Framework.Web.Json;

namespace Yudao.UnitTests.Web;

/// <summary>
/// LocalDateTime 字段按 yudao TimestampLocalDateTimeDeserializer：空白为 null、数字按毫秒时间戳、含 T 按 ISO_DATE_TIME、
/// 其它按 Hutool DateUtil.parse 常用格式；失败按系统异常。时区固定 Asia/Shanghai。
/// </summary>
public class JavaJsonBodyDateTimeTests
{
    public sealed class Sample
    {
        public DateTime? Time { get; set; }

        public List<DateTime?>? Times { get; set; }
    }

    private static readonly TimeZoneInfo Shanghai = TimeZoneInfo.FindSystemTimeZoneById("Asia/Shanghai");

    private static DateTime? ReadTime(string value) =>
        ((Sample)JavaJsonBody.Read(typeof(Sample), Encoding.UTF8.GetBytes($$"""{"time":{{value}}}"""), Shanghai)).Time;

    [Theory]
    [InlineData("null")]
    [InlineData("\"\"")]
    [InlineData("\"  \"")]
    [InlineData("\"\\u3000\\t\"")]
    public void BlankIsNull(string value) => Assert.Null(ReadTime(value));

    [Theory]
    [InlineData("1767196800000")]
    [InlineData("\"1767196800000\"")]
    [InlineData("\" 1767196800000 \"")]
    public void EpochMillisUseConfiguredZone(string value) =>
        Assert.Equal(new DateTime(2026, 1, 1, 0, 0, 0), ReadTime(value));

    [Fact]
    public void NegativeEpochMillis() =>
        Assert.Equal(new DateTime(1970, 1, 1, 7, 59, 59, 999), ReadTime("-1"));

    [Theory]
    [InlineData("2026-01-01T08:30", "2026-01-01 08:30:00.0000000")]
    [InlineData("2026-01-01T08:30:15", "2026-01-01 08:30:15.0000000")]
    [InlineData("2026-01-01T08:30:15.5", "2026-01-01 08:30:15.5000000")]
    [InlineData("2026-01-01T08:30:15.123456789", "2026-01-01 08:30:15.1234567")]
    [InlineData("2026-01-01T00:00:00Z", "2026-01-01 08:00:00.0000000")]
    [InlineData("2026-01-01T00:00:00+08:00", "2026-01-01 00:00:00.0000000")]
    [InlineData("2026-01-01T00:00:00-01:30", "2026-01-01 09:30:00.0000000")]
    [InlineData("2026-01-01T00:00:00+00:00:30", "2026-01-01 07:59:30.0000000")]
    public void IsoDateTime(string text, string expected) =>
        Assert.Equal(Expected(expected), ReadTime($"\"{text}\""));

    [Theory]
    [InlineData("2026-03-04 05:06:07", "2026-03-04 05:06:07.0000000")]
    [InlineData("2026-03-04 05:06", "2026-03-04 05:06:00.0000000")]
    [InlineData("2026-03-04", "2026-03-04 00:00:00.0000000")]
    [InlineData("2026/03/04 05:06:07", "2026-03-04 05:06:07.0000000")]
    [InlineData("2026/03/04", "2026-03-04 00:00:00.0000000")]
    public void HutoolCommonFormats(string text, string expected) =>
        Assert.Equal(Expected(expected), ReadTime($"\"{text}\""));

    [Theory]
    [InlineData("true")]
    [InlineData("{}")]
    [InlineData("[]")]
    [InlineData("1.5")]
    [InlineData("\"99999999999999999999\"")]
    [InlineData("\"abc\"")]
    [InlineData("\"2026-02-30T00:00\"")]
    [InlineData("\"2026-01-01T24:00\"")]
    [InlineData("\"2026-01-01T00:00+19:00\"")]
    [InlineData("\"2026-01-01t00:00\"")]
    [InlineData("\"2026-02-30\"")]
    public void UnparsableIsSystemError(string value) =>
        Assert.Throws<InvalidOperationException>(() => ReadTime(value));

    [Fact]
    public void CollectionMembers()
    {
        var sample = (Sample)JavaJsonBody.Read(
            typeof(Sample), Encoding.UTF8.GetBytes("""{"times":[1767196800000,"2026-01-01",null]}"""), Shanghai);
        Assert.Equal([new DateTime(2026, 1, 1), new DateTime(2026, 1, 1), null], sample.Times!);
    }

    [Fact]
    public void MissingZoneIsSystemError() =>
        Assert.Throws<InvalidOperationException>(() =>
            JavaJsonBody.Read(typeof(Sample), Encoding.UTF8.GetBytes("""{"time":"2026-01-01"}""")));

    private static DateTime Expected(string text) =>
        DateTime.ParseExact(text, "yyyy-MM-dd HH:mm:ss.fffffff", System.Globalization.CultureInfo.InvariantCulture);
}
