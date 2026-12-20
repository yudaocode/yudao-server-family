using System.Globalization;
using Xunit;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.UnitTests.Web;

/// <summary>
/// Double、Float 查询参数的十六进制浮点逐条对照 JDK 17.0.17 的 <c>Double.valueOf</c>、<c>Float.valueOf</c> 实跑（探针
/// <c>dotnet/artifacts/r56/hex-float-probe/HexFloatProbe.java</c>，不入库；结果 <c>testdata/hex-float-java-probe.tsv</c>：原文、double 位模式与
/// toString、float 位模式与 toString，或 NumberFormatException 消息）。覆盖平局取偶、次正规数、溢出、指数超出 long 与非法写法；按位比较。
/// </summary>
public class HexFloatProbeTests
{
    private static string Got(string input, bool toFloat)
    {
        if (!SpringConversion.TryParseJavaFloating(input, toFloat, out var value, out var error))
        {
            return "ERR " + error;
        }
        return toFloat
            ? ((uint)BitConverter.SingleToInt32Bits((float)value)).ToString("x", CultureInfo.InvariantCulture)
            : ((ulong)BitConverter.DoubleToInt64Bits(value)).ToString("x", CultureInfo.InvariantCulture);
    }

    /// <summary>Java 一栏去掉 toString，只留位模式或错误消息。</summary>
    private static string Want(string column) => column.StartsWith("ERR ", StringComparison.Ordinal) ? column : column[..column.IndexOf(' ', StringComparison.Ordinal)];

    [Fact]
    public void HexFloatingMatchesJava()
    {
        var lines = System.IO.File.ReadAllLines(Path.Combine(AppContext.BaseDirectory, "Web", "testdata", "hex-float-java-probe.tsv"));
        Assert.True(lines.Length >= 79, $"只有 {lines.Length} 行");
        var failures = new List<string>();
        foreach (var line in lines)
        {
            var parts = line.Split('\t');
            Assert.Equal(3, parts.Length);
            var input = parts[0].Replace("%20", " ", StringComparison.Ordinal);
            foreach (var (toFloat, column) in new[] { (false, parts[1]), (true, parts[2]) })
            {
                var got = Got(input, toFloat);
                if (got != Want(column))
                {
                    failures.Add($"{parts[0]} {(toFloat ? "float" : "double")}: {got} ≠ {column}");
                }
            }
        }
        Assert.Empty(failures);
    }

    [Theory]
    [InlineData("0x1p3", 8d)]
    [InlineData("-0x1.4p1", -2.5d)]
    [InlineData("0x.8p1", 1d)]
    [InlineData("+0X.8P1F", 1d)]
    public void TypicalValues(string input, double expected)
    {
        Assert.True(SpringConversion.TryParseJavaFloating(input, false, out var value, out _));
        Assert.Equal(expected, value);
    }
}
