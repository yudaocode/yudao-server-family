using System.Globalization;
using System.Text;
using Xunit;
using Yudao.Framework.Ip;

namespace Yudao.UnitTests.Ip;

/// <summary>
/// 地区与 IP（移植 Go <c>framework/ip</c> 的测试）：testdata/java.tsv 是 Java 9be291b8 的 <c>IPUtils#getAreaId</c>
/// （ip2region 2.7.0、JDK 17.0.17）对 testdata/cases.tsv 的 196 条输入（十六进制 UTF-8）的实跑结果。
/// </summary>
public class IpUtilsTests
{
    private static readonly string TestData = Path.Combine(AppContext.BaseDirectory, "Ip", "testdata");

    private static List<string[]> ReadTsv(string name) =>
        [.. System.IO.File.ReadAllLines(Path.Combine(TestData, name), Encoding.UTF8).Select(line => line.Split('\t'))];

    [Fact]
    public void MatchesJava()
    {
        var cases = ReadTsv("cases.tsv");
        var expected = ReadTsv("java.tsv");
        Assert.Equal(196, cases.Count);
        Assert.Equal(cases.Count, expected.Count);
        var failures = new List<string>();
        for (var i = 0; i < cases.Count; i++)
        {
            var (row, want) = (cases[i], expected[i]);
            Assert.Equal(row[0], want[0]);
            var input = Encoding.UTF8.GetString(Convert.FromHexString(row[1]));
            string got;
            try
            {
                got = "OK\t" + IpUtils.GetAreaId(input).ToString(CultureInfo.InvariantCulture);
            }
            catch (IpLookupException e)
            {
                got = "ERR\t" + (e.IsNumberFormat ? "NumberFormatException" : "Exception");
            }
            if (got != want[1] + "\t" + want[2])
            {
                failures.Add($"{row[0]} \"{input}\"：得到 {got}，Java {want[1]}\t{want[2]}");
            }
        }
        Assert.Empty(failures);
    }

    /// <summary>十进制数字表与 JDK 17.0.17 枚举的 <c>Character#digit(c, 10) &gt;= 0</c> 的 BMP 字符一致。</summary>
    [Fact]
    public void JavaDigits()
    {
        var rows = ReadTsv("digits-jdk17.txt");
        Assert.Equal("count=370", rows[^1][0]);
        var zeros = rows[..^1].Select(row => (char)int.Parse(row[0][2..], NumberStyles.HexNumber, CultureInfo.InvariantCulture));
        Assert.Equal(zeros, IpUtils.JavaDigitZeros);
        var count = 0;
        for (var c = 0; c <= 0xFFFF; c++)
        {
            if (IpUtils.JavaDigit((char)c) >= 0)
            {
                count++;
            }
        }
        Assert.Equal(370, count);
    }

    /// <summary><c>Integer#parseInt(s)</c> 的符号、溢出与非 ASCII 数字（结果经 JDK 17.0.17 jshell 核对，同 Go 用例）。</summary>
    [Fact]
    public void ParseJavaInt()
    {
        (string Text, int Want)[] ok =
        [
            ("0", 0), ("-0", 0), ("+7", 7), ("007", 7), ("2147483647", int.MaxValue), ("-2147483648", int.MinValue),
            ("\u0663", 3), ("\uFF11\uFF12", 12), ("+\uFF10", 0), ("00000000000000000002147483647", int.MaxValue),
        ];
        foreach (var (text, want) in ok)
        {
            Assert.Equal(want, IpUtils.ParseJavaInt(text));
        }
        string[] bad = ["", "+", "-", "2147483648", "-2147483649", "1 ", " 1", "1.0", "++1", "+-1", "\U0001D7CF", "\uFFFD", "99999999999"];
        foreach (var text in bad)
        {
            Assert.Null(IpUtils.ParseJavaInt(text));
        }
    }

    [Fact]
    public void Areas()
    {
        Assert.Equal(4047, AreaUtils.Count); // area.csv 4046 行加「全球」
        var china = AreaUtils.GetArea(Area.IdChina);
        Assert.NotNull(china);
        Assert.Equal("中国", china.Name);
        Assert.Equal(Area.IdGlobal, china.Parent?.Id);
        Assert.Equal(34, china.Children.Count);
        var first = china.Children[0];
        Assert.Equal((110000, "北京市", 2), (first.Id, first.Name, first.Type));
        Assert.Null(AreaUtils.GetArea(999999));
        (int Id, string Want)[] cases =
        [
            (310106, "上海市 上海市 静安区"), (110101, "北京市 北京市 东城区"), (110000, "北京市"), (166, "美国"),
            (Area.IdChina, "中国"), (Area.IdGlobal, "全球"),
        ];
        foreach (var (id, want) in cases)
        {
            Assert.Equal(want, AreaUtils.Format(id));
        }
        Assert.Null(AreaUtils.Format(999999));
    }
}
