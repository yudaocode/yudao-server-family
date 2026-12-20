using System.Numerics;
using SqlSugar;
using Xunit;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Db;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 超出 .NET decimal 的 BigDecimal 查询值：解析保留 Java 的无标度整数与标度，toString / toPlainString 同 JDK 17，比较条件按库生成 SQL
/// （值放得进 decimal 时为 decimal 参数，放不下时 PostgreSQL 为 toString 文本参数 CAST 为 numeric、MySQL 为写进 SQL 的 toPlainString）。
/// </summary>
public class BigDecimalTests
{
    private static BigDecimal Parse(string text)
    {
        Assert.True(SpringConversion.TryParseBigDecimal(text, out var value, out var error), error);
        return value;
    }

    /// <summary>期望值为 JDK 17 的 <c>new BigDecimal(原文)</c> 的 unscaledValue、scale、toString、toPlainString。</summary>
    [Theory]
    [InlineData("12.50", "1250", 2, "12.50", "12.50")]
    [InlineData("1e2", "1", -2, "1E+2", "100")]
    [InlineData("-0", "0", 0, "0", "0")]
    [InlineData("0.00", "0", 2, "0.00", "0.00")]
    [InlineData("0e3", "0", -3, "0E+3", "0")]
    [InlineData("0.000001", "1", 6, "0.000001", "0.000001")]
    [InlineData("0.0000001", "1", 7, "1E-7", "0.0000001")]
    [InlineData("-123.456e-10", "-123456", 13, "-1.23456E-8", "-0.0000000123456")]
    [InlineData("100000000000000000000000000000", "100000000000000000000000000000", 0, "100000000000000000000000000000", "100000000000000000000000000000")]
    [InlineData("12345678901234567890123456789012.5", "123456789012345678901234567890125", 1, "12345678901234567890123456789012.5", "12345678901234567890123456789012.5")]
    [InlineData("1e400", "1", -400, "1E+400", null)]
    [InlineData("-1.5e-400", "-15", 401, "-1.5E-400", null)]
    [InlineData("１２.５", "125", 1, "12.5", "12.5")]
    public void KeepsJavaUnscaledAndScale(string text, string unscaled, int scale, string javaString, string? plain)
    {
        var value = Parse(text);
        Assert.Equal(BigInteger.Parse(unscaled, System.Globalization.CultureInfo.InvariantCulture), value.Unscaled);
        Assert.Equal(scale, value.Scale);
        Assert.Equal(javaString, value.ToString());
        if (plain is not null)
        {
            Assert.Equal(plain, value.ToPlainString(1000));
        }
    }

    [Fact]
    public void PlainStringExpandsUpToLimit()
    {
        Assert.Equal("1" + new string('0', 400), Parse("1e400").ToPlainString(401));
        Assert.Equal("-0." + new string('0', 399) + "15", Parse("-1.5e-400").ToPlainString(1000));
        Assert.Throws<InvalidOperationException>(() => Parse("1e400").ToPlainString(400));
        Assert.Throws<InvalidOperationException>(() => Parse("1e2147483647").ToPlainString(BigDecimalConditions.MaxPlainLength));
    }

    /// <summary>标度 0 与其它标度同样按上限检查（33144e8 评审 R1-GLM-05 的直接方法实跑：12345、-1234 在上限 4 时原样返回）。</summary>
    [Fact]
    public void PlainStringChecksLimitForZeroScale()
    {
        Assert.Equal("1234", Parse("1234").ToPlainString(4));
        Assert.Throws<InvalidOperationException>(() => Parse("12345").ToPlainString(4));
        Assert.Throws<InvalidOperationException>(() => Parse("-1234").ToPlainString(4));
        Assert.Throws<InvalidOperationException>(() => Parse("123.4").ToPlainString(4));
        Assert.Throws<InvalidOperationException>(() => Parse("1.234e3").ToPlainString(3));
        Assert.Equal("0", Parse("0").ToPlainString(1));
        Assert.Equal("0", Parse("0e5").ToPlainString(0));
    }

    /// <summary>
    /// 长串末尾 0 一次整除去掉，结果不变（修订前逐位除十，末尾 0 每翻一倍耗时约四倍）；放不下时不论末尾 0 多少都返回 false。
    /// </summary>
    [Theory]
    [InlineData(1000)]
    [InlineData(8000)]
    [InlineData(40000)]
    public void TrailingZerosAreStrippedAtOnce(int zeros)
    {
        var watch = System.Diagnostics.Stopwatch.StartNew();
        Assert.True(Parse("1." + new string('0', zeros)).TryToDecimal(out var one));
        Assert.Equal(1m, one);
        Assert.Equal("1.0000000000000000000000000000", one.ToString(System.Globalization.CultureInfo.InvariantCulture));
        Assert.True(Parse("12345678901234567890123456789" + new string('0', zeros) + "e-" + zeros).TryToDecimal(out var wide));
        Assert.Equal(12345678901234567890123456789m, wide);
        Assert.False(Parse("1." + new string('0', zeros) + "1").TryToDecimal(out _));
        Assert.False(Parse("79228162514264337593543950336" + new string('0', zeros) + "e-" + zeros).TryToDecimal(out _));
        Assert.True(watch.Elapsed < TimeSpan.FromSeconds(5), $"{zeros} 个末尾 0 用了 {watch.Elapsed}");
    }

    [Theory]
    [InlineData("12.50", true, "12.50")]
    [InlineData("1e2", true, "100")]
    [InlineData("79228162514264337593543950335", true, "79228162514264337593543950335")]
    [InlineData("79228162514264337593543950336", false, null)]
    [InlineData("100000000000000000000000000000", false, null)]
    [InlineData("1.0000000000000000000000000000", true, "1.0000000000000000000000000000")]
    [InlineData("1.00000000000000000000000000000", true, "1.0000000000000000000000000000")]
    [InlineData("0.0000000000000000000000000001", true, "0.0000000000000000000000000001")]
    [InlineData("0.00000000000000000000000000001", false, null)]
    [InlineData("12.50000000000000000000000000001", false, null)]
    [InlineData("0e-28", true, "0.0000000000000000000000000000")]
    [InlineData("0e-29", false, null)]
    [InlineData("0e1", false, null)]
    public void ConvertsToDecimalOnlyWithoutLoss(string text, bool fits, string? expected)
    {
        var ok = Parse(text).TryToDecimal(out var value);
        Assert.Equal(fits, ok);
        if (fits)
        {
            Assert.Equal(expected, value.ToString(System.Globalization.CultureInfo.InvariantCulture));
        }
    }

    private sealed class Row
    {
        public long Id { get; set; }
    }

    private static KeyValuePair<string, List<SugarParameter>> Sql(DbType type, string op, string text)
    {
        var connection = type == DbType.MySql ? "Server=127.0.0.1;Port=1;Database=x;Uid=u;Pwd=p" : "Host=127.0.0.1;Port=1;Database=x;Username=u;Password=p";
        using var db = new SqlSugarClient(new ConnectionConfig { DbType = type, ConnectionString = connection, IsAutoCloseConnection = true });
        return db.Queryable<Row>().AS("t").WhereBigDecimal(db, "amount", op, Parse(text), "p5").ToSql();
    }

    [Fact]
    public void ConditionSqlByDialect()
    {
        var fits = Sql(DbType.MySql, "=", "12.50");
        Assert.EndsWith("WHERE `amount` = @p5", fits.Key.TrimEnd(), StringComparison.Ordinal);
        Assert.Equal(12.50m, Assert.Single(fits.Value).Value);
        var mysql = Sql(DbType.MySql, "<>", "-1e30");
        Assert.EndsWith("WHERE `amount` <> -1" + new string('0', 30), mysql.Key.TrimEnd(), StringComparison.Ordinal);
        Assert.Empty(mysql.Value);
        var postgres = Sql(DbType.PostgreSQL, ">=", "1.5e-400");
        Assert.EndsWith("WHERE \"amount\" >= CAST(@p5 AS numeric)", postgres.Key.TrimEnd(), StringComparison.Ordinal);
        Assert.Equal("1.5E-400", Assert.Single(postgres.Value).Value);
        Assert.Throws<ArgumentException>(() => Sql(DbType.MySql, "= 1 OR", "1"));
    }
}
