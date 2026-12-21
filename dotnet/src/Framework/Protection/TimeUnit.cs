namespace Yudao.Framework.Protection;

/// <summary>
/// 时间单位，对应 Java <c>java.util.concurrent.TimeUnit</c>（限流窗口与幂等超时的单位）。
/// </summary>
public enum TimeUnit
{
    Nanoseconds,
    Microseconds,
    Milliseconds,
    Seconds,
    Minutes,
    Hours,
    Days,
}

/// <summary>
/// 时间单位换算，语义同 Java：向零截断，溢出时取 long 的边界值。
/// </summary>
public static class TimeUnits
{
    private const long NanosPerSecond = 1_000_000_000L;
    private const long NanosPerMilli = 1_000_000L;

    /// <summary>Java <c>TimeUnit#toSeconds</c>：不足 1 秒的部分舍去。</summary>
    public static long ToSeconds(this TimeUnit unit, long duration) => Convert(duration, unit, NanosPerSecond);

    /// <summary>Java <c>TimeUnit#toMillis</c>：不足 1 毫秒的部分舍去。</summary>
    public static long ToMillis(this TimeUnit unit, long duration) => Convert(duration, unit, NanosPerMilli);

    private static long Convert(long duration, TimeUnit unit, long targetNanos)
    {
        var unitNanos = UnitNanos(unit);
        if (unitNanos >= targetNanos)
        {
            var ratio = unitNanos / targetNanos;
            var max = long.MaxValue / ratio;
            if (duration > max)
            {
                return long.MaxValue;
            }
            if (duration < -max)
            {
                return long.MinValue;
            }
            return duration * ratio;
        }
        return duration / (targetNanos / unitNanos);
    }

    private static long UnitNanos(TimeUnit unit) => unit switch
    {
        TimeUnit.Nanoseconds => 1L,
        TimeUnit.Microseconds => 1_000L,
        TimeUnit.Milliseconds => NanosPerMilli,
        TimeUnit.Seconds => NanosPerSecond,
        TimeUnit.Minutes => 60L * NanosPerSecond,
        TimeUnit.Hours => 3_600L * NanosPerSecond,
        TimeUnit.Days => 86_400L * NanosPerSecond,
        _ => throw new ArgumentOutOfRangeException(nameof(unit), unit, "不支持的时间单位"),
    };
}
