using System.Text;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Web.Json;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 请求体的 LocalDate 字段（代码生成的原生 DATE 列，<c>DateOnly?</c>）按 jsr310 LocalDateDeserializer：数组、ISO 日期、ISO 日期时间、纪元日；
/// 文本解析失败为 InvalidFormatException（「请求参数类型错误:原值」），记号类型不对为 MismatchedInputException（「请求参数类型错误:字段」），
/// 日期无效按系统异常（yudao GlobalExceptionHandler）。
/// </summary>
public class JavaJsonBodyLocalDateTests
{
    public sealed class Sample
    {
        public DateOnly? Date { get; set; }
    }

    private static DateOnly? Read(string value) =>
        ((Sample)JavaJsonBody.Read(typeof(Sample), Encoding.UTF8.GetBytes($$"""{"date":{{value}}}"""), TimeZoneInfo.Utc)).Date;

    [Theory]
    [InlineData("[2000,1,2]")]
    [InlineData("\"2000-01-02\"")]
    [InlineData("\" 2000-01-02 \"")]
    [InlineData("\"2000-01-02T10:20:30\"")]
    [InlineData("\"2000-01-02T23:00:00Z\"")]
    [InlineData("10958")]
    public void Parses(string value) => Assert.Equal(new DateOnly(2000, 1, 2), Read(value));

    [Theory]
    [InlineData("null")]
    [InlineData("\"\"")]
    [InlineData("\"  \"")]
    [InlineData("[]")]
    public void Null(string value) => Assert.Null(Read(value));

    [Theory]
    [InlineData("\"2000/01/02\"", "请求参数类型错误:2000/01/02")]
    [InlineData("\" 2000-02-30 \"", "请求参数类型错误:2000-02-30")]
    [InlineData("true", "请求参数类型错误:date")]
    [InlineData("{}", "请求参数类型错误:date")]
    [InlineData("1.5", "请求参数类型错误:date")]
    [InlineData("[\"2000\",1,2]", "请求参数类型错误:date")]
    [InlineData("[2000,1,2,3]", "请求参数类型错误:date")]
    [InlineData("[2000,1]", "请求参数类型错误:date")]
    public void TypeMismatch(string value, string message)
    {
        var e = Assert.Throws<ServiceException>(() => Read(value));
        Assert.Equal((GlobalErrorCodes.BadRequest.Code, message), (e.Code, e.Message));
    }

    [Theory]
    [InlineData("[2000,13,1]")]
    [InlineData("[2000,\"1\",2]")]
    [InlineData("99999999999")]
    public void InvalidDateIsSystemError(string value) => Assert.Throws<InvalidOperationException>(() => Read(value));
}
