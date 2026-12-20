namespace Yudao.Framework.Common.Util.Time;

/// <summary>
/// 显式配置时区的时钟。数据库 datetime 列存该时区的墙上时间（与 Java LocalDateTime 一致），
/// 实体里的 <see cref="DateTime"/> 一律是 Kind=Unspecified 的该时区时间。
/// </summary>
public sealed class AppClock
{
    public AppClock(TimeZoneInfo timeZone, TimeProvider? timeProvider = null)
    {
        TimeZone = timeZone;
        _timeProvider = timeProvider ?? TimeProvider.System;
    }

    private readonly TimeProvider _timeProvider;

    public TimeZoneInfo TimeZone { get; }

    /// <summary>
    /// 当前时间（配置时区的墙上时间，精确到毫秒，与 Java LocalDateTime.now() 写入 datetime 列的效果一致）。
    /// </summary>
    public DateTime Now()
    {
        var local = TimeZoneInfo.ConvertTimeFromUtc(_timeProvider.GetUtcNow().UtcDateTime, TimeZone);
        return DateTime.SpecifyKind(local.AddTicks(-(local.Ticks % TimeSpan.TicksPerMillisecond)), DateTimeKind.Unspecified);
    }

    /// <summary>当前的毫秒时间戳（System.currentTimeMillis）。</summary>
    public long NowMillis() => _timeProvider.GetUtcNow().ToUnixTimeMilliseconds();

    /// <summary>
    /// 配置时区的墙上时间转毫秒时间戳（Jackson 输出 LocalDateTime 的方式）。
    /// </summary>
    public long ToEpochMilli(DateTime value)
    {
        var utc = TimeZoneInfo.ConvertTimeToUtc(DateTime.SpecifyKind(value, DateTimeKind.Unspecified), TimeZone);
        return new DateTimeOffset(utc, TimeSpan.Zero).ToUnixTimeMilliseconds();
    }

    /// <summary>
    /// 毫秒时间戳转配置时区的墙上时间。
    /// </summary>
    public DateTime FromEpochMilli(long epochMilli)
    {
        var utc = DateTimeOffset.FromUnixTimeMilliseconds(epochMilli).UtcDateTime;
        return DateTime.SpecifyKind(TimeZoneInfo.ConvertTimeFromUtc(utc, TimeZone), DateTimeKind.Unspecified);
    }

    /// <summary>
    /// 是否已过当前时间（Java LocalDateTimeUtils.isBefore(expires, now) / DateUtils.isExpired）。
    /// </summary>
    public bool IsExpired(DateTime value) => Now() > value;
}
