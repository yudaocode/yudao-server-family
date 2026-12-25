using System.Globalization;
using System.Text;
using Xunit;
using Yudao.Framework.Excel;
using Yudao.Framework.Web.Multipart;

namespace Yudao.UnitTests.Excel;

/// <summary>
/// 不是 xlsx、xls 的内容按 CSV 读。期望值取自固定 Java 9be291b8 的 <c>ExcelUtils.read</c> 实跑（列 a、b 为 String，n 为 Long），与 Rust、Go 的单测同源：
/// 每行写成 <c>[a|b|n]</c>，<c>-</c> 为 null。
/// </summary>
public class CsvReaderTests
{
    [Theory]
    [InlineData("not an excel file", "")]
    [InlineData("a,b\n", "")]
    [InlineData("a,b,n\r\n名,x,1\r\n", "[名|x|1]")]
    [InlineData("x\ny", "[-|-|-]")]
    // BOM、表头去空白、重名取第一列、列顺序无关、缺列
    [InlineData("\uFEFFa,b\n1,2", "[1|2|-]")]
    [InlineData(" a , b \n1,2", "[1|2|-]")]
    [InlineData("a,a,b\n1,2,3", "[1|3|-]")]
    [InlineData("b,a\n1,2", "[2|1|-]")]
    [InlineData("a,b,n\n1", "[1|-|-]")]
    // 空行跳过，只有空单元格的行保留
    [InlineData("a,b\na\n\n\r\na", "[a|-|-][a|-|-]")]
    [InlineData("a,b\n,\n,,\n \n", "[-|-|-][-|-|-][-|-|-]")]
    [InlineData("a,b\n\"\"", "[-|-|-]")]
    // 双引号
    [InlineData("a,b\n\",\"", "[,|-|-]")]
    [InlineData("a,b\na\"a", "[a\"a|-|-]")]
    [InlineData("a,b\n\"a\" ,a", "[a|a|-]")]
    [InlineData("a,b,n\n\"x \"\"y\"\", z\nw\" ,b\"c,\" 7 \"", "[x \"y\", z\nw|b\"c|7]")]
    // 双引号没有配对时丢弃最后一条
    [InlineData("a,b\na\n\"a", "[a|-|-]")]
    [InlineData("a,b,n\nx,,\n\"y,1", "[x|-|-]")]
    // 全是空白为空单元格，只剩控制字符为空串
    [InlineData("a,b,n\n\u3000,\0,", "[-||-]")]
    public void RowsFollowJava(string content, string expected)
    {
        Assert.Equal(expected, Format(content));
    }

    [Theory]
    [InlineData("1", "1")]
    [InlineData(" 5 ", "5")]
    [InlineData("+1", "1")]
    [InlineData("-1.9", "-1")]
    [InlineData("5.", "5")]
    [InlineData(".5", "0")]
    [InlineData("1E+2", "100")]
    [InlineData("120e-1", "12")]
    [InlineData("１２", "12")]
    [InlineData("１２.５e１", "125")]
    [InlineData("٣", "3")]
    [InlineData("9223372036854775808", "-9223372036854775808")]
    [InlineData("1e19", "-8446744073709551616")]
    [InlineData("1e2000000000", "0")]
    public void TextConvertsToLongLikeBigDecimal(string text, string expected)
    {
        Assert.Equal($"[x|y|{expected}]", Format($"a,b,n\nx,y,\"{text}\""));
    }

    [Theory]
    [InlineData("a,b\n\"a\"a")]
    [InlineData("a,b,n\n,,z")]
    [InlineData("a,b,n\n,,\0")]
    [InlineData("a,b,n\n,,.")]
    [InlineData("a,b,n\n,,+-1")]
    [InlineData("a,b,n\n,,1e")]
    [InlineData("a,b,n\n,,1 2")]
    [InlineData("a,b,n\n,,0x10")]
    [InlineData("a,b,n\n,,1e2147483648")]
    [InlineData("a,b,n\n,,\U0001D7CF")]
    public void BadQuotesAndBadNumbersFailTheWholeFile(string content)
    {
        Assert.Throws<ExcelException>(() => Format(content));
    }

    /// <summary>期望值为 JDK 17 的实跑结果，与 Go <c>TestJavaUTF8</c> 相同。</summary>
    [Theory]
    [InlineData("61E4B8ADF09F9880", "a中😀")]
    [InlineData("E4B861", "\uFFFDa")]
    [InlineData("EDA08061", "\uFFFDa")]
    [InlineData("EDA061", "\uFFFDa")]
    [InlineData("EDBF", "\uFFFD")]
    [InlineData("ED9FBFED", "\uD7FF\uFFFD")]
    [InlineData("E08080", "\uFFFD\uFFFD\uFFFD")]
    [InlineData("F4908080", "\uFFFD\uFFFD\uFFFD\uFFFD")]
    [InlineData("C080", "\uFFFD\uFFFD")]
    public void InvalidUtf8IsReplacedLikeTheJdk(string hex, string expected)
    {
        Assert.Equal(expected, JavaCharsets.DecodeUtf8(Convert.FromHexString(hex)));
    }

    [Fact]
    public void TheCellLimitAlsoAppliesToCsv()
    {
        var content = Encoding.UTF8.GetBytes("a,b\n1,2");
        Assert.Single(XlsxReader.Read(content, new ExcelReadOptions { MaxCells = 4 }));
        Assert.Throws<ExcelException>(() => XlsxReader.Read(content, new ExcelReadOptions { MaxCells = 3 }));
    }

    private static string Format(string content) =>
        string.Concat(XlsxReader.Read(Encoding.UTF8.GetBytes(content)).Select(row =>
            $"[{row.GetString("a") ?? "-"}|{row.GetString("b") ?? "-"}|{row.GetLong("n")?.ToString(CultureInfo.InvariantCulture) ?? "-"}]"));
}
