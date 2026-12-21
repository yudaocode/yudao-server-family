using SqlSugar;
using Xunit;
using Yudao.Framework.Db;

namespace Yudao.UnitTests.Db;

/// <summary>
/// PostgreSQL 写入前 DateTime 参数按 PgJDBC 的规则四舍五入到微秒（e2e test_datetime_precision：30.123456789 存 30.123457，
/// 30.9999999 进位到 31 秒）。
/// </summary>
public class MicrosecondRoundingTests
{
    private static readonly DateTime Base = new(2099, 1, 1, 10, 20, 30, DateTimeKind.Unspecified);

    [Theory]
    [InlineData(6_543_210, 6_543_210)] // .654321 不变
    [InlineData(1_234_567, 1_234_570)] // .123456789 解析为 .1234567，进位到 .123457
    [InlineData(1_234_564, 1_234_560)] // .1234564 舍去
    [InlineData(1_234_565, 1_234_570)] // 恰好 500 纳秒进位
    [InlineData(9_999_999, 10_000_000)] // .9999999 进位到下一秒
    public void RoundsHalfUp(long ticks, long expected) =>
        Assert.Equal(Base.AddTicks(expected), DbFactory.RoundToMicroseconds(Base.AddTicks(ticks)));

    [Fact]
    public void MaxValueDoesNotOverflow() =>
        Assert.Equal(DateTime.MaxValue.AddTicks(-9), DbFactory.RoundToMicroseconds(DateTime.MaxValue));

    [Fact]
    public void OnlyDateTimeParametersChange()
    {
        var parameters = new[] { new SugarParameter("@a", Base.AddTicks(1_234_567)), new SugarParameter("@b", 1_234_567L) };
        DbFactory.RoundDateTimeParameters(parameters);
        Assert.Equal(Base.AddTicks(1_234_570), parameters[0].Value);
        Assert.Equal(1_234_567L, parameters[1].Value);
    }
}
