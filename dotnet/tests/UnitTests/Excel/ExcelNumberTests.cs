using Xunit;
using Yudao.Framework.Excel;

namespace Yudao.UnitTests.Excel;

/// <summary>数值单元格原文按 <c>BigDecimal</c> 解析：文法、<c>toPlainString</c> 与 <c>longValue</c>。</summary>
public class ExcelNumberTests
{
    [Theory]
    [InlineData("42", true)]
    [InlineData("-42", true)]
    [InlineData("+4.5", true)]
    [InlineData("1.5601691300E10", true)]
    [InlineData("1e-3", true)]
    [InlineData(".5", true)]
    [InlineData("5.", true)]
    [InlineData("", false)]
    [InlineData("-", false)]
    [InlineData(".", false)]
    [InlineData("1e", false)]
    [InlineData("1e+", false)]
    [InlineData("1.2.3", false)]
    [InlineData("0x10", false)]
    [InlineData("NaN", false)]
    [InlineData("Inf", false)]
    [InlineData("1 2", false)]
    [InlineData("1e99999999999", false)]
    public void ValidatesTheBigDecimalGrammar(string raw, bool valid)
    {
        Assert.Equal(valid, ExcelNumber.IsValid(raw));
    }

    [Theory]
    [InlineData("42", "42")]
    [InlineData("-42", "-42")]
    [InlineData("1.9E1", "19")]
    [InlineData("1.5601691300E10", "15601691300")]
    [InlineData("0.000123", "0.000123")]
    [InlineData("1.50", "1.50")]
    [InlineData("1e2", "100")]
    [InlineData("1234.5678", "1234.5678")]
    [InlineData("0E-3", "0.000")]
    [InlineData("12e-1", "1.2")]
    public void PlainStringKeepsTheScaleAndNeverUsesExponents(string raw, string expected)
    {
        Assert.Equal(expected, ExcelNumber.ToPlainString(raw));
    }

    [Theory]
    [InlineData("42", 42L)]
    [InlineData("-42", -42L)]
    [InlineData("1234.5678", 1234L)]
    [InlineData("-7.9", -7L)]
    [InlineData("0.99", 0L)]
    [InlineData("1.5601691300E10", 15601691300L)]
    [InlineData("1e3", 1000L)]
    [InlineData("9223372036854775807", long.MaxValue)]
    [InlineData("9223372036854775808", long.MinValue)]
    [InlineData("18446744073709551617", 1L)]
    [InlineData("1e1000000", 0L)]
    public void LongValueTruncatesTowardZeroAndKeepsTheLow64Bits(string raw, long expected)
    {
        Assert.Equal(expected, ExcelNumber.ToLongValue(raw));
    }
}
