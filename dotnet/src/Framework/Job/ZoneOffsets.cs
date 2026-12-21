// 本文件改写自 Quartz 2.5.2（org.quartz-scheduler:quartz:2.5.2）的 org/quartz/CronExpression.java 所依赖的 Java 时区语义：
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
// sun.util.calendar.ZoneInfo 墙上时间偏移的可观察行为独立实现，不含 JDK 源码；改动明细与归属见同目录 NOTICE。

using System.Collections.Concurrent;

namespace Yudao.Framework.Job;

/// <summary>
/// <see cref="TimeZoneInfo"/> 的偏移查询，补上 .NET 没有的「按墙上时间取偏移」：<see cref="WallOffsetMillis"/> 取最后一个
/// 「切换时刻 + 切换后偏移 &lt;= 墙上时间」的切换后偏移（Java <c>ZoneInfo#getOffsetsByWall</c> 的 WALL_TIME）。
/// 切换时刻按年份分桶，用 6 小时步长扫描偏移变化并二分到毫秒，扫描结果缓存。
/// </summary>
internal sealed class ZoneOffsets
{
    private const long DayMillis = 86_400_000L;
    private const long ScanStepMillis = 6 * 3_600_000L;

    // DateTimeOffset 的有效范围（0001-01-01 至 9999-12-31），查询时按两端各留一天收敛
    private const long MinInstant = -62_135_596_800_000L + DayMillis;
    private const long MaxInstant = 253_402_300_799_999L - DayMillis;

    private static readonly System.Runtime.CompilerServices.ConditionalWeakTable<TimeZoneInfo, ZoneOffsets> Cache = [];

    private readonly TimeZoneInfo _zone;
    private readonly ConcurrentDictionary<long, Transition[]> _years = new();

    private ZoneOffsets(TimeZoneInfo zone)
    {
        _zone = zone;
    }

    private readonly record struct Transition(long Instant, long OffsetAfterMillis);

    public static ZoneOffsets For(TimeZoneInfo zone) => Cache.GetValue(zone, static z => new ZoneOffsets(z));

    /// <summary>时刻（毫秒）对应的总偏移（毫秒）。</summary>
    public long OffsetMillis(long instant)
    {
        var clamped = Math.Clamp(instant, MinInstant, MaxInstant);
        return (long)_zone.GetUtcOffset(DateTimeOffset.FromUnixTimeMilliseconds(clamped)).TotalMilliseconds;
    }

    /// <summary>
    /// 墙上时间 <paramref name="wall"/>（按 UTC 解释的毫秒）对应的总偏移。从 wall 之前两天的时段起向后找，
    /// 任何时区的偏移都不超过一天，起点所在的时段一定满足条件；最多看 16 个切换。
    /// </summary>
    public long WallOffsetMillis(long wall)
    {
        var start = wall - (2 * DayMillis);
        var offset = OffsetMillis(start);
        var seen = 0;
        for (var year = YearOf(start - DayMillis); year <= YearOf(wall + DayMillis); year++)
        {
            foreach (var transition in TransitionsOf(year))
            {
                if (transition.Instant <= start)
                {
                    continue;
                }
                if (seen++ >= 16 || transition.Instant + transition.OffsetAfterMillis > wall)
                {
                    return offset;
                }
                offset = transition.OffsetAfterMillis;
            }
        }
        return offset;
    }

    private static long YearOf(long instant)
    {
        var (year, _, _) = JavaGregorianCalendar.CivilFromDays(JavaGregorianCalendar.FloorDiv(Math.Clamp(instant, MinInstant, MaxInstant), DayMillis));
        return year;
    }

    private static long YearStart(long year) =>
        (JavaGregorianCalendar.FixedDateOf(year, 1) - 719_163L) * DayMillis;

    private Transition[] TransitionsOf(long year)
    {
        if (year < 1 || year > 9998)
        {
            return [];
        }
        return _years.GetOrAdd(year, Scan);
    }

    private Transition[] Scan(long year)
    {
        var transitions = new List<Transition>();
        var end = YearStart(year + 1);
        var previous = YearStart(year) - ScanStepMillis;
        var previousOffset = OffsetMillis(previous);
        for (var t = YearStart(year); t < end; t += ScanStepMillis)
        {
            var offset = OffsetMillis(t);
            if (offset != previousOffset)
            {
                var low = previous;
                var high = t;
                while (high - low > 1)
                {
                    var mid = low + ((high - low) / 2);
                    if (OffsetMillis(mid) == previousOffset)
                    {
                        low = mid;
                    }
                    else
                    {
                        high = mid;
                    }
                }
                transitions.Add(new Transition(high, offset));
            }
            previous = t;
            previousOffset = offset;
        }
        return [.. transitions];
    }
}
