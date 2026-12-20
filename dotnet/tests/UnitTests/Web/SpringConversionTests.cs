using Xunit;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.UnitTests.Web;

/// <summary>
/// Spring 6.2 请求参数的数值、布尔转换与失败文案（NumberUtils.parseNumber、Long.decode、StringToBooleanConverter）。
/// </summary>
public class SpringConversionTests
{
    [Theory]
    [InlineData("12", 12L)]
    [InlineData("+12", 12L)]
    [InlineData("-12", -12L)]
    [InlineData("0x1F", 31L)]
    [InlineData("0X1f", 31L)]
    [InlineData("#10", 16L)]
    [InlineData("-0x10", -16L)]
    [InlineData("9223372036854775807", long.MaxValue)]
    [InlineData("-0x8000000000000000", long.MinValue)]
    public void ParsesLongLikeSpring(string text, long expected)
    {
        Assert.Equal(expected, SpringConversion.ParseInteger(text, 64));
    }

    [Theory]
    [InlineData("abc")]
    [InlineData("0x")]
    [InlineData("0x-1")]
    [InlineData("0x1g")]
    [InlineData("9223372036854775808")]
    [InlineData("0x8000000000000000")]
    [InlineData("1.5")]
    public void RejectsInvalidLong(string text)
    {
        Assert.Null(SpringConversion.ParseInteger(text, 64));
    }

    [Fact]
    public void IntegerRangeFollowsBits()
    {
        Assert.Equal(int.MaxValue, SpringConversion.ParseInteger("2147483647", 32));
        Assert.Null(SpringConversion.ParseInteger("2147483648", 32));
        Assert.Equal(int.MinValue, SpringConversion.ParseInteger("-0x80000000", 32));
    }

    [Theory]
    [InlineData("abc", "For input string: \"abc\"")]
    [InlineData("0x1g", "For input string: \"1g\" under radix 16")]
    [InlineData("-#zz", "For input string: \"-zz\" under radix 16")]
    [InlineData("0x-1", "Sign character in wrong position")]
    public void NumberErrorMessages(string text, string expected)
    {
        Assert.Equal(expected, SpringConversion.NumberError(text));
    }

    [Fact]
    public void TrimAllWhitespaceRemovesInnerWhitespace()
    {
        Assert.Equal("1,x,2", SpringConversion.TrimAllWhitespace("1, x ,2"));
        Assert.Equal("12", SpringConversion.TrimAllWhitespace("\t1 2\n"));
        Assert.True(SpringConversion.TryConvertInteger("  ", 64, out var blank, out _));
        Assert.Null(blank);
        Assert.False(SpringConversion.TryConvertInteger(" a b ", 64, out _, out var trimmed));
        Assert.Equal("ab", trimmed);
    }

    [Theory]
    [InlineData("true", true)]
    [InlineData(" ON ", true)]
    [InlineData("yes", true)]
    [InlineData("1", true)]
    [InlineData("false", false)]
    [InlineData("Off", false)]
    [InlineData("no", false)]
    [InlineData("0", false)]
    public void ParsesBooleans(string text, bool expected)
    {
        Assert.True(SpringConversion.TryParseBoolean(text, out var value));
        Assert.Equal(expected, value);
    }

    [Fact]
    public void BlankBooleanIsNullAndOthersFail()
    {
        Assert.True(SpringConversion.TryParseBoolean("  ", out var blank));
        Assert.Null(blank);
        Assert.False(SpringConversion.TryParseBoolean("2", out _));
    }

    [Fact]
    public void MismatchMessagesMatchSpring()
    {
        var param = SpringConversion.ParamMismatch("id", "java.lang.String", "java.lang.Long", "For input string: \"abc\"");
        Assert.Equal(400, param.Code);
        Assert.Equal("请求参数类型错误:Method parameter 'id': Failed to convert value of type 'java.lang.String' to required type " +
            "'java.lang.Long'; For input string: \"abc\"", param.Message);
        var property = SpringConversion.PropertyMismatch("status", "java.lang.Integer", "x");
        Assert.Equal("请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Integer' " +
            "for property 'status'; For input string: \"x\"", property.Message);
    }
}
