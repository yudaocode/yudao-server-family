using System.Globalization;
using Xunit;
using Yudao.Framework.Job;

namespace Yudao.UnitTests.Job;

/// <summary>
/// <see cref="CronExpression"/> 的可读用例：期望值都是 Quartz 2.5.2（JDK 25 上的 Java 实跑，tzdata 2026）的输出
/// （<c>tools/FocusProbe.java</c>、<c>tools/ParseFocus.java</c>），不是按直觉写的；全量差分见 <see cref="CronQuartzProbeTests"/>。
/// </summary>
public class CronExpressionTests
{
    private const string Pattern = "yyyy-MM-dd'T'HH:mm:sszzz";

    private static string Next(string zone, string start, string expression, int count)
    {
        var tz = TimeZoneInfo.FindSystemTimeZoneById(zone);
        var cron = new CronExpression(expression, tz);
        var times = cron.GetNextTimes(DateTimeOffset.Parse(start, CultureInfo.InvariantCulture), count);
        return string.Join(" ; ", times.Select(t => t.ToString(Pattern, CultureInfo.InvariantCulture)));
    }

    [Theory]
    // 最近的工作日：15 日是周二；1 日是周六时顺延到 3 日；LW 是本月最后一个工作日（2027-02-28 是周日，取周五 26 日）
    [InlineData("UTC", "2026-12-06T00:00:00Z", "0 0 12 15W * ?", "2026-12-15T12:00:00+00:00 ; 2027-01-15T12:00:00+00:00 ; 2027-02-15T12:00:00+00:00")]
    [InlineData("UTC", "2026-07-15T00:00:00Z", "0 0 12 1W * ?", "2026-08-03T12:00:00+00:00 ; 2026-09-01T12:00:00+00:00 ; 2026-10-01T12:00:00+00:00")]
    [InlineData("UTC", "2026-12-06T00:00:00Z", "0 0 12 LW * ?", "2026-12-31T12:00:00+00:00 ; 2027-01-29T12:00:00+00:00 ; 2027-02-26T12:00:00+00:00")]
    // 每月最后一天、倒数第 3 天，闰年二月
    [InlineData("UTC", "2027-01-31T13:00:00Z", "0 0 12 L * ?", "2027-02-28T12:00:00+00:00 ; 2027-03-31T12:00:00+00:00 ; 2027-04-30T12:00:00+00:00")]
    [InlineData("UTC", "2028-01-31T13:00:00Z", "0 0 12 L * ?", "2028-02-29T12:00:00+00:00 ; 2028-03-31T12:00:00+00:00")]
    [InlineData("UTC", "2026-12-06T00:00:00Z", "0 0 12 L-3 * ?", "2026-12-28T12:00:00+00:00 ; 2027-01-28T12:00:00+00:00 ; 2027-02-25T12:00:00+00:00")]
    // 本月最后一个周五（6L、FRIL）；第 N 个周几（2#3 是第三个周一，MON#5 没有第五个周一的月份被跳过）
    [InlineData("UTC", "2026-12-06T00:00:00Z", "0 0 12 ? * 6L", "2026-12-25T12:00:00+00:00 ; 2027-01-29T12:00:00+00:00 ; 2027-02-26T12:00:00+00:00")]
    [InlineData("UTC", "2026-12-06T00:00:00Z", "0 0 12 ? * FRIL", "2026-12-25T12:00:00+00:00 ; 2027-01-29T12:00:00+00:00")]
    [InlineData("UTC", "2026-12-06T00:00:00Z", "0 0 12 ? * 2#3", "2026-12-21T12:00:00+00:00 ; 2027-01-18T12:00:00+00:00 ; 2027-02-15T12:00:00+00:00")]
    [InlineData("UTC", "2026-12-06T00:00:00Z", "0 0 12 ? * MON#5", "2027-03-29T12:00:00+00:00 ; 2027-05-31T12:00:00+00:00 ; 2027-08-30T12:00:00+00:00")]
    // 范围、步长、跨界范围（22-2 是晚上十点到凌晨两点）
    [InlineData("UTC", "2026-12-06T00:00:00Z", "0 0/20 8-9 * * ?", "2026-12-06T08:00:00+00:00 ; 2026-12-06T08:20:00+00:00 ; 2026-12-06T08:40:00+00:00 ; 2026-12-06T09:00:00+00:00")]
    [InlineData("UTC", "2026-12-06T10:00:00Z", "0 0 22-2 ? * *", "2026-12-06T22:00:00+00:00 ; 2026-12-06T23:00:00+00:00 ; 2026-12-07T00:00:00+00:00 ; 2026-12-07T01:00:00+00:00 ; 2026-12-07T02:00:00+00:00")]
    [InlineData("UTC", "2026-12-06T10:00:00Z", "0 0 0 29 FEB ? 2028-2040", "2028-02-29T00:00:00+00:00 ; 2032-02-29T00:00:00+00:00")]
    // Quartz 的怪癖：99 被当作「*」、名称之后多余的字符被忽略、toUpperCase 把 ſ 变成 S、# 之后接受全角数字
    [InlineData("UTC", "2026-12-06T10:00:00Z", "0 99 * * * ?", "2026-12-06T10:01:00+00:00 ; 2026-12-06T10:02:00+00:00")]
    [InlineData("UTC", "2026-12-06T10:00:00Z", "0 0 0 ? * MONFOO", "2026-12-07T00:00:00+00:00 ; 2026-12-14T00:00:00+00:00")]
    [InlineData("UTC", "2026-12-06T10:00:00Z", "0 0 0 ? * \u017Fun", "2026-12-13T00:00:00+00:00 ; 2026-12-20T00:00:00+00:00")]
    [InlineData("UTC", "2026-12-06T10:00:00Z", "0 0 0 ? * 1#\uFF13", "2026-12-20T00:00:00+00:00 ; 2027-01-17T00:00:00+00:00")]
    [InlineData("Asia/Shanghai", "2026-12-06T10:00:00+08:00", "0 0 12 * * ?", "2026-12-06T12:00:00+08:00 ; 2026-12-07T12:00:00+08:00")]
    [InlineData("Asia/Kolkata", "2026-12-06T00:00:00Z", "0 0 6 * * ?", "2026-12-06T06:00:00+05:30 ; 2026-12-07T06:00:00+05:30")]
    // 周一到周五：周六周日跳过
    [InlineData("UTC", "2026-12-06T00:00:00Z", "0 0 12 ? * MON-FRI", "2026-12-07T12:00:00+00:00 ; 2026-12-08T12:00:00+00:00 ; 2026-12-09T12:00:00+00:00 ; 2026-12-10T12:00:00+00:00 ; 2026-12-11T12:00:00+00:00 ; 2026-12-14T12:00:00+00:00")]
    public void NextTimesMatchQuartz(string zone, string start, string expression, string expected) =>
        Assert.Equal(expected, Next(zone, start, expression, expected.Split(" ; ").Length));

    [Theory]
    // 夏令时开始：纽约 2027-03-14 02:00 跳到 03:00，不存在的 02:30 在 Quartz 里整天被跳过（不是顺延到 03:30）；01:30 照常
    [InlineData("America/New_York", "2027-03-13T12:00:00Z", "0 30 2 * * ?", "2027-03-15T02:30:00-04:00 ; 2027-03-16T02:30:00-04:00 ; 2027-03-17T02:30:00-04:00")]
    [InlineData("America/New_York", "2027-03-13T12:00:00Z", "0 30 1 * * ?", "2027-03-14T01:30:00-05:00 ; 2027-03-15T01:30:00-04:00 ; 2027-03-16T01:30:00-04:00")]
    // 夏令时结束：重复的 01:30 取后一次（-05:00），前一次（-04:00）不触发
    [InlineData("America/New_York", "2027-11-06T12:00:00Z", "0 30 1 * * ?", "2027-11-07T01:30:00-05:00 ; 2027-11-08T01:30:00-05:00 ; 2027-11-09T01:30:00-05:00 ; 2027-11-10T01:30:00-05:00")]
    [InlineData("America/New_York", "2027-11-06T12:00:00Z", "0 0 0/1 * * ?", "2027-11-06T09:00:00-04:00")]
    [InlineData("Europe/Berlin", "2027-03-27T00:00:00Z", "0 0 2 * * ?", "2027-03-27T02:00:00+01:00 ; 2027-03-29T02:00:00+02:00 ; 2027-03-30T02:00:00+02:00")]
    [InlineData("Europe/Berlin", "2027-10-30T00:00:00Z", "0 30 2 * * ?", "2027-10-30T02:30:00+02:00 ; 2027-10-31T02:30:00+01:00 ; 2027-11-01T02:30:00+01:00 ; 2027-11-02T02:30:00+01:00")]
    // 半小时与 45 分钟偏移的时区
    [InlineData("Australia/Lord_Howe", "2027-04-03T00:00:00Z", "0 45 1 * * ?", "2027-04-04T01:45:00+10:30 ; 2027-04-05T01:45:00+10:30 ; 2027-04-06T01:45:00+10:30")]
    [InlineData("Pacific/Chatham", "2027-09-25T00:00:00Z", "0 30 2 * * ?", "2027-09-26T02:30:00+12:45 ; 2027-09-27T02:30:00+13:45 ; 2027-09-28T02:30:00+13:45")]
    [InlineData("America/Santiago", "2027-09-04T00:00:00Z", "0 30 0 * * ?", "2027-09-04T00:30:00-04:00 ; 2027-09-06T00:30:00-03:00 ; 2027-09-07T00:30:00-03:00")]
    public void DaylightSavingFollowsJavaCalendar(string zone, string start, string expression, string expected) =>
        Assert.Equal(expected, Next(zone, start, expression, expected.Split(" ; ").Length));

    [Fact]
    public void PastYearHasNoNextTime()
    {
        var cron = new CronExpression("0 0 0 1 1 ? 2025", TimeZoneInfo.Utc);
        Assert.Null(cron.GetNextValidTimeAfter(new DateTimeOffset(2026, 12, 6, 10, 0, 0, TimeSpan.Zero)));
        Assert.Empty(cron.GetNextTimes(new DateTimeOffset(2026, 12, 6, 10, 0, 0, TimeSpan.Zero), 5));
    }

    [Fact]
    public void GetNextTimesStopsAtLastFireTimeAndIgnoresMilliseconds()
    {
        var utc = TimeZoneInfo.Utc;
        var start = new DateTimeOffset(2026, 12, 6, 10, 0, 3, 500, TimeSpan.Zero);
        var times = new CronExpression("0/10 * * * * ?", utc).GetNextTimes(start, 3);
        Assert.Equal([10, 20, 30], times.Select(t => t.Second));
        Assert.All(times, t => Assert.Equal(0, t.Millisecond));
        Assert.Single(new CronExpression("0 0 0 1 1 ? 2027", utc).GetNextTimes(start, 5));
        Assert.Empty(new CronExpression("0 0 0 1 1 ? 2027", utc).GetNextTimes(start, 0));
    }

    [Fact]
    public void EmptyFieldThrowsComputeExceptionLikeJava()
    {
        // 秒字段只有逗号：解析通过（StringTokenizer 跳过空串），计算时取空集合的 first() 抛 NoSuchElementException
        var cron = new CronExpression(", 0 0 ? * *", TimeZoneInfo.Utc);
        var e = Assert.Throws<CronComputeException>(() => cron.GetNextValidTimeAfter(DateTimeOffset.UnixEpoch));
        Assert.Equal("NoSuchElementException", e.JavaException);
    }

    [Theory]
    [InlineData("0 0 12 * * ?", true)]
    [InlineData("0 0 12 * * ? *", true)]
    [InlineData("0 0 0 ? * mon", true)]
    [InlineData("0 0 0 1,2 * ?x", true)]
    [InlineData("0 0 0 ? ? ?", false)]
    [InlineData("0 0 0 * * *", false)]
    [InlineData("0 0 0 * *", false)]
    [InlineData("0 0 0 L-31 * ?", false)]
    [InlineData("0 0 0 ? * MON#6", false)]
    [InlineData("0 0 0 1 1 ? 2025 2026", false)]
    [InlineData("", false)]
    public void IsValidExpressionFollowsQuartz(string expression, bool valid)
    {
        Assert.Equal(valid, CronExpression.IsValidExpression(expression));
        if (valid)
        {
            CronExpression.ValidateExpression(expression);
        }
        else
        {
            Assert.Throws<CronParseException>(() => CronExpression.ValidateExpression(expression));
        }
    }

    [Theory]
    // 消息与偏移照 Quartz（Java 实跑）：偏移是字段内的位置，很多检查传 -1 或 0
    [InlineData("0 0 0 L-31 * ?", "Offset from last day must be <= 30", 2)]
    [InlineData("0 0 0 * *", "Unexpected end of expression.", 9)]
    [InlineData("0 0 0 ? ? ?", "'?' can only be specified for Day-of-Month or Day-of-Week.", 1)]
    [InlineData("0 0 0 * * *", "Support for specifying both a day-of-week AND a day-of-month parameter is not implemented.", 0)]
    [InlineData("0 0 0 ? * MON#6", "A numeric value between 1 and 5 must follow the '#' option", 4)]
    [InlineData("0 0 0 ? * MON,FRIL", "Support for specifying 'L' with other days of the week is not implemented", -1)]
    [InlineData("0 60 0 * * ?", "Minute and Second values must be between 0 and 59", -1)]
    [InlineData("0 0 0 ? * XYZ", "Invalid Day-of-Week value: 'XYZ'", 0)]
    [InlineData("", "Unexpected end of expression.", 0)]
    [InlineData("0 0 0 1 JAN-FOO ?", "Invalid Month value: 'FOO'", 4)]
    [InlineData("0 0 0 1 1 ? 2025/", "'/' must be followed by an integer.", 4)]
    [InlineData("0 0 0 1 1 ? 2025 2026", "Invalid expression has too many terms: 0 0 0 1 1 ? 2025 2026", -1)]
    [InlineData("0 0 0/60 * * ?", "Increment >= 24 : 60", 3)]
    [InlineData("0 0 0 32W * ?", "The 'W' option does not make sense with values larger than 31 (max number of days in a month)", 2)]
    [InlineData("0 0 0 ? * 0", "Day-of-Week values must be between 1 and 7", -1)]
    public void ParseExceptionCarriesQuartzMessageAndOffset(string expression, string message, int offset)
    {
        var e = Assert.Throws<CronParseException>(() => CronExpression.ValidateExpression(expression));
        Assert.Equal(message, e.Message);
        Assert.Equal(offset, e.ErrorOffset);
    }

    [Fact]
    public void ExpressionIsUpperCasedLikeJava()
    {
        var cron = new CronExpression("0 0 0 ? * mon", TimeZoneInfo.Utc);
        Assert.Equal("0 0 0 ? * MON", cron.ToString());
        Assert.Equal("0 0 0 ? * MON", cron.Expression);
    }

    [Fact]
    public void NullArgumentsAreRejectedLikeJava()
    {
        Assert.Throws<ArgumentNullException>(() => CronExpression.IsValidExpression(null!));
        Assert.Throws<ArgumentNullException>(() => new CronExpression(null!, TimeZoneInfo.Utc));
    }
}
