// 本文件改写自 Quartz 2.5.2（org.quartz-scheduler:quartz:2.5.2）的 org/quartz/CronExpression.java 所依赖的 Java Calendar 语义：
//
//   All content copyright Terracotta, Inc., unless otherwise indicated. All rights reserved.
//   Copyright IBM Corp. 2024, 2025
//
// Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance
// with the License. A copy of the License is in the LICENSE file of this directory, or at
// http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
// either express or implied. See the License for the specific language governing permissions and limitations
// under the License.
//
// 改写声明：yudao-server-family 项目于 2026 年由 Java 改写为 C#，本文件不是 Quartz 的原文件，按 OpenJDK 17 的
// java.util.GregorianCalendar 宽松换算与 sun.util.calendar.ZoneInfo 的墙上时间偏移的可观察行为独立实现，不含 JDK 源码；
// 改动明细与归属见同目录 NOTICE。

namespace Yudao.Framework.Job;

/// <summary>
/// 照 <c>java.util.GregorianCalendar</c> 的宽松模式：<see cref="Set"/> 只记下字段，<see cref="Get"/>、<see cref="TimeInMillis"/> 时按全部字段
/// 算出时刻（月份、日、时、分、秒溢出时进位），再从时刻回算字段。墙上时间按 <see cref="ZoneOffsets.WallOffsetMillis"/> 换算：
/// 夏令时开始时跳过的时刻按切换前的偏移解释（落到切换之后），回拨时重复的时刻取后一次。Quartz 计算的年份都在 1970 之后，不处理儒略历。
/// </summary>
internal sealed class JavaGregorianCalendar
{
    // Java Calendar 的字段（只列 Quartz CronExpression 用到的）
    public const int Year = 0;
    public const int Month = 1;
    public const int DayOfMonth = 2;
    public const int HourOfDay = 3;
    public const int Minute = 4;
    public const int Second = 5;
    public const int Millisecond = 6;
    public const int DayOfWeek = 7;

    private const long DayMillis = 86_400_000L;

    /// <summary>1970-01-01 的固定日编号（Java CalendarUtils：0001-01-01 为 1）。</summary>
    private const long EpochFixedDate = 719_163L;

    private readonly ZoneOffsets _zone;
    private readonly long[] _fields = new long[7]; // 年、月（0 起）、日、时、分、秒、毫秒
    private long _millis;
    private bool _dirty;

    public JavaGregorianCalendar(ZoneOffsets zone, long millis)
    {
        _zone = zone;
        SetTimeInMillis(millis);
    }

    public void SetTimeInMillis(long millis)
    {
        _millis = millis;
        var local = unchecked(millis + _zone.OffsetMillis(millis));
        var days = FloorDiv(local, DayMillis);
        var timeOfDay = local - days * DayMillis;
        var (year, month, day) = CivilFromDays(days);
        _fields[Year] = year;
        _fields[Month] = month - 1;
        _fields[DayOfMonth] = day;
        _fields[HourOfDay] = timeOfDay / 3_600_000L;
        _fields[Minute] = timeOfDay / 60_000L % 60;
        _fields[Second] = timeOfDay / 1000L % 60;
        _fields[Millisecond] = timeOfDay % 1000L;
        _dirty = false;
    }

    public void Set(int field, long value)
    {
        _fields[field] = value;
        _dirty = true;
    }

    public long Get(int field)
    {
        Complete();
        if (field == DayOfWeek)
        {
            var days = FixedDateOf(_fields[Year], _fields[Month] + 1) + _fields[DayOfMonth] - 1 - EpochFixedDate;
            return FloorMod(days + 4, 7) + 1; // 1970-01-01 是星期四；Calendar.SUNDAY = 1
        }
        return _fields[field];
    }

    public long TimeInMillis() => _dirty ? ComputeTime() : _millis;

    private void Complete()
    {
        if (_dirty)
        {
            SetTimeInMillis(ComputeTime());
        }
    }

    /// <summary><c>GregorianCalendar#computeTime</c> 的宽松换算（整数运算与 Java long 一样按补码溢出）。</summary>
    private long ComputeTime()
    {
        unchecked
        {
            var year = _fields[Year];
            var month = _fields[Month];
            year += FloorDiv(month, 12);
            month = FloorMod(month, 12);
            var fixedDate = FixedDateOf(year, month + 1) + _fields[DayOfMonth] - 1;
            var timeOfDay = (((_fields[HourOfDay] * 60 + _fields[Minute]) * 60 + _fields[Second]) * 1000) + _fields[Millisecond];
            fixedDate += timeOfDay / DayMillis;
            timeOfDay %= DayMillis;
            while (timeOfDay < 0)
            {
                timeOfDay += DayMillis;
                fixedDate--;
            }
            var wall = ((fixedDate - EpochFixedDate) * DayMillis) + timeOfDay;
            return wall - _zone.WallOffsetMillis(wall);
        }
    }

    /// <summary>公历 year 年 month（1 起）月 1 日的固定日编号。</summary>
    internal static long FixedDateOf(long year, long month)
    {
        unchecked
        {
            var prev = year - 1;
            var days = (365 * prev) + FloorDiv(prev, 4) - FloorDiv(prev, 100) + FloorDiv(prev, 400) + (((367 * month) - 362) / 12);
            if (month > 2)
            {
                days -= IsLeap(year) ? 1 : 2;
            }
            return days + 1;
        }
    }

    internal static bool IsLeap(long year) => FloorMod(year, 4) == 0 && (FloorMod(year, 100) != 0 || FloorMod(year, 400) == 0);

    internal static long FloorDiv(long a, long b)
    {
        var q = a / b;
        if (a % b != 0 && (a < 0) != (b < 0))
        {
            q--;
        }
        return q;
    }

    internal static long FloorMod(long a, long b) => a - (FloorDiv(a, b) * b);

    /// <summary>自 1970-01-01 起的天数转公历年月日（月 1 起）。</summary>
    internal static (long Year, long Month, long Day) CivilFromDays(long days)
    {
        var z = days + 719_468;
        var era = FloorDiv(z, 146_097);
        var doe = z - (era * 146_097);
        var yoe = (doe - (doe / 1460) + (doe / 36_524) - (doe / 146_096)) / 365;
        var doy = doe - ((365 * yoe) + (yoe / 4) - (yoe / 100));
        var mp = ((5 * doy) + 2) / 153;
        var day = doy - (((153 * mp) + 2) / 5) + 1;
        var month = mp < 10 ? mp + 3 : mp - 9;
        var year = yoe + (era * 400) + (month <= 2 ? 1 : 0);
        return (year, month, day);
    }
}
