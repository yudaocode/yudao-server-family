// 本文件改写自 Quartz 2.5.2（org.quartz-scheduler:quartz:2.5.2）的 org/quartz/CronExpression.java：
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
// 改写声明：yudao-server-family 项目于 2026 年由 Java 改写为 C#（getTimeAfter 及其辅助方法），Calendar 换成
// JavaGregorianCalendar 的宽松换算，运行时异常改为 JavaRuntimeException 后在公开入口转成 CronComputeException；
// 改动明细与归属见同目录 NOTICE。

namespace Yudao.Framework.Job;

public sealed partial class CronExpression
{
    /// <summary>CronExpression#getTimeAfter 的逐行移植。</summary>
    private long? TimeAfter(long afterMillis)
    {
        var cl = new JavaGregorianCalendar(_zoneOffsets, 0);
        // 向后移一秒，计算的是「之后」的时刻；不处理毫秒
        afterMillis = unchecked(afterMillis + 1000);
        cl.SetTimeInMillis(afterMillis);
        cl.Set(JavaGregorianCalendar.Millisecond, 0);

        while (true)
        {
            if (cl.Get(JavaGregorianCalendar.Year) > 2999)
            {
                return null; // 防止死循环
            }

            var sec = (int)cl.Get(JavaGregorianCalendar.Second);
            var min = (int)cl.Get(JavaGregorianCalendar.Minute);

            // 秒
            if (_seconds.TryCeiling(sec, out var ceiling))
            {
                sec = ceiling;
            }
            else
            {
                sec = _seconds.First();
                min++;
                cl.Set(JavaGregorianCalendar.Minute, min);
            }
            cl.Set(JavaGregorianCalendar.Second, sec);

            min = (int)cl.Get(JavaGregorianCalendar.Minute);
            var hr = (int)cl.Get(JavaGregorianCalendar.HourOfDay);
            var t = -1;

            // 分
            if (_minutes.TryCeiling(min, out ceiling))
            {
                t = min;
                min = ceiling;
            }
            else
            {
                min = _minutes.First();
                hr++;
            }
            if (min != t)
            {
                cl.Set(JavaGregorianCalendar.Second, 0);
                cl.Set(JavaGregorianCalendar.Minute, min);
                SetCalendarHour(cl, hr);
                continue;
            }
            cl.Set(JavaGregorianCalendar.Minute, min);

            hr = (int)cl.Get(JavaGregorianCalendar.HourOfDay);
            var day = (int)cl.Get(JavaGregorianCalendar.DayOfMonth);
            t = -1;

            // 时
            if (_hours.TryCeiling(hr, out ceiling))
            {
                t = hr;
                hr = ceiling;
            }
            else
            {
                hr = _hours.First();
                day++;
            }
            if (hr != t)
            {
                cl.Set(JavaGregorianCalendar.Second, 0);
                cl.Set(JavaGregorianCalendar.Minute, 0);
                cl.Set(JavaGregorianCalendar.DayOfMonth, day);
                SetCalendarHour(cl, hr);
                continue;
            }
            cl.Set(JavaGregorianCalendar.HourOfDay, hr);

            day = (int)cl.Get(JavaGregorianCalendar.DayOfMonth);
            var mon = (int)cl.Get(JavaGregorianCalendar.Month) + 1;
            t = -1;
            var tmon = mon;

            // 日
            var dayOfMSpec = !_daysOfMonth.Contains(NoSpecInt);
            var dayOfWSpec = !_daysOfWeek.Contains(NoSpecInt);
            if (dayOfMSpec && !dayOfWSpec)
            {
                // 按每月第几天
                var year = (int)cl.Get(JavaGregorianCalendar.Year);
                var hasSmallest = FindSmallestDay(day, mon, year, _daysOfMonth, out var smallestDay);
                var hasWeekday = FindSmallestDay(day, mon, year, _nearestWeekdays, out var weekdayDay);
                t = day;
                day = -1;
                if (hasWeekday)
                {
                    day = weekdayDay;
                    var tcal = new JavaGregorianCalendar(_zoneOffsets, _timeProvider.GetUtcNow().ToUnixTimeMilliseconds());
                    tcal.Set(JavaGregorianCalendar.Second, 0);
                    tcal.Set(JavaGregorianCalendar.Minute, 0);
                    tcal.Set(JavaGregorianCalendar.HourOfDay, 0);
                    tcal.Set(JavaGregorianCalendar.DayOfMonth, day);
                    tcal.Set(JavaGregorianCalendar.Month, mon - 1);
                    tcal.Set(JavaGregorianCalendar.Year, cl.Get(JavaGregorianCalendar.Year));

                    var ldom = LastDayOfMonth(mon, (int)cl.Get(JavaGregorianCalendar.Year));
                    var dow = tcal.Get(JavaGregorianCalendar.DayOfWeek);
                    if (dow == 7 && day == 1)
                    {
                        day += 2; // 周六且是 1 号
                    }
                    else if (dow == 7)
                    {
                        day--;
                    }
                    else if (dow == 1 && day == ldom)
                    {
                        day -= 2; // 周日且是月末
                    }
                    else if (dow == 1)
                    {
                        day++;
                    }

                    tcal.Set(JavaGregorianCalendar.Second, sec);
                    tcal.Set(JavaGregorianCalendar.Minute, min);
                    tcal.Set(JavaGregorianCalendar.HourOfDay, hr);
                    tcal.Set(JavaGregorianCalendar.DayOfMonth, day);
                    tcal.Set(JavaGregorianCalendar.Month, mon - 1);
                    if (tcal.TimeInMillis() < afterMillis)
                    {
                        day = -1;
                    }
                }

                var needAdvance = false;
                if (hasSmallest)
                {
                    if (day == -1 || smallestDay < day)
                    {
                        day = smallestDay;
                        needAdvance = true;
                    }
                }
                else if (day == -1)
                {
                    day = 1;
                    mon++;
                    needAdvance = true;
                }
                if (needAdvance && (day != t || mon != tmon))
                {
                    cl.Set(JavaGregorianCalendar.Second, 0);
                    cl.Set(JavaGregorianCalendar.Minute, 0);
                    cl.Set(JavaGregorianCalendar.HourOfDay, 0);
                    cl.Set(JavaGregorianCalendar.DayOfMonth, day);
                    cl.Set(JavaGregorianCalendar.Month, mon - 1);
                    continue;
                }
            }
            else if (dayOfWSpec && !dayOfMSpec)
            {
                // 按星期
                if (_lastDayOfWeek)
                {
                    // 本月最后一个星期几
                    var dow = _daysOfWeek.First();
                    var cDow = (int)cl.Get(JavaGregorianCalendar.DayOfWeek);
                    var daysToAdd = 0;
                    if (cDow < dow)
                    {
                        daysToAdd = dow - cDow;
                    }
                    if (cDow > dow)
                    {
                        daysToAdd = dow + (7 - cDow);
                    }
                    var lDay = LastDayOfMonth(mon, (int)cl.Get(JavaGregorianCalendar.Year));
                    if (day + daysToAdd > lDay)
                    {
                        // 本月的已经错过
                        cl.Set(JavaGregorianCalendar.Second, 0);
                        cl.Set(JavaGregorianCalendar.Minute, 0);
                        cl.Set(JavaGregorianCalendar.HourOfDay, 0);
                        cl.Set(JavaGregorianCalendar.DayOfMonth, 1);
                        cl.Set(JavaGregorianCalendar.Month, mon);
                        continue;
                    }
                    while (day + daysToAdd + 7 <= lDay)
                    {
                        daysToAdd += 7;
                    }
                    day += daysToAdd;
                    if (daysToAdd > 0)
                    {
                        cl.Set(JavaGregorianCalendar.Second, 0);
                        cl.Set(JavaGregorianCalendar.Minute, 0);
                        cl.Set(JavaGregorianCalendar.HourOfDay, 0);
                        cl.Set(JavaGregorianCalendar.DayOfMonth, day);
                        cl.Set(JavaGregorianCalendar.Month, mon - 1);
                        continue;
                    }
                }
                else if (_nthDayOfWeek != 0)
                {
                    // 本月第 N 个星期几
                    var dow = _daysOfWeek.First();
                    var cDow = (int)cl.Get(JavaGregorianCalendar.DayOfWeek);
                    var daysToAdd = 0;
                    if (cDow < dow)
                    {
                        daysToAdd = dow - cDow;
                    }
                    else if (cDow > dow)
                    {
                        daysToAdd = dow + (7 - cDow);
                    }
                    var dayShifted = daysToAdd > 0;
                    day += daysToAdd;
                    var weekOfMonth = day / 7;
                    if (day % 7 > 0)
                    {
                        weekOfMonth++;
                    }
                    daysToAdd = (_nthDayOfWeek - weekOfMonth) * 7;
                    day += daysToAdd;
                    if (daysToAdd < 0 || day > LastDayOfMonth(mon, (int)cl.Get(JavaGregorianCalendar.Year)))
                    {
                        cl.Set(JavaGregorianCalendar.Second, 0);
                        cl.Set(JavaGregorianCalendar.Minute, 0);
                        cl.Set(JavaGregorianCalendar.HourOfDay, 0);
                        cl.Set(JavaGregorianCalendar.DayOfMonth, 1);
                        cl.Set(JavaGregorianCalendar.Month, mon);
                        continue;
                    }
                    else if (daysToAdd > 0 || dayShifted)
                    {
                        cl.Set(JavaGregorianCalendar.Second, 0);
                        cl.Set(JavaGregorianCalendar.Minute, 0);
                        cl.Set(JavaGregorianCalendar.HourOfDay, 0);
                        cl.Set(JavaGregorianCalendar.DayOfMonth, day);
                        cl.Set(JavaGregorianCalendar.Month, mon - 1);
                        continue;
                    }
                }
                else
                {
                    var cDow = (int)cl.Get(JavaGregorianCalendar.DayOfWeek);
                    var dow = _daysOfWeek.First();
                    if (_daysOfWeek.TryCeiling(cDow, out ceiling))
                    {
                        dow = ceiling;
                    }
                    var daysToAdd = 0;
                    if (cDow < dow)
                    {
                        daysToAdd = dow - cDow;
                    }
                    if (cDow > dow)
                    {
                        daysToAdd = dow + (7 - cDow);
                    }
                    var lDay = LastDayOfMonth(mon, (int)cl.Get(JavaGregorianCalendar.Year));
                    if (day + daysToAdd > lDay)
                    {
                        // 会越过月末
                        cl.Set(JavaGregorianCalendar.Second, 0);
                        cl.Set(JavaGregorianCalendar.Minute, 0);
                        cl.Set(JavaGregorianCalendar.HourOfDay, 0);
                        cl.Set(JavaGregorianCalendar.DayOfMonth, 1);
                        cl.Set(JavaGregorianCalendar.Month, mon);
                        continue;
                    }
                    else if (daysToAdd > 0)
                    {
                        cl.Set(JavaGregorianCalendar.Second, 0);
                        cl.Set(JavaGregorianCalendar.Minute, 0);
                        cl.Set(JavaGregorianCalendar.HourOfDay, 0);
                        cl.Set(JavaGregorianCalendar.DayOfMonth, day + daysToAdd);
                        cl.Set(JavaGregorianCalendar.Month, mon - 1);
                        continue;
                    }
                }
            }
            else
            {
                throw JavaRuntimeException.UnsupportedOperation();
            }
            cl.Set(JavaGregorianCalendar.DayOfMonth, day);

            mon = (int)cl.Get(JavaGregorianCalendar.Month) + 1;
            var yr = (int)cl.Get(JavaGregorianCalendar.Year);
            t = -1;

            // 表达式永远不会触发时，到这里结束
            if (yr > _maxYear)
            {
                return null;
            }

            // 月
            if (_months.TryCeiling(mon, out ceiling))
            {
                t = mon;
                mon = ceiling;
            }
            else
            {
                mon = _months.First();
                yr++;
            }
            if (mon != t)
            {
                cl.Set(JavaGregorianCalendar.Second, 0);
                cl.Set(JavaGregorianCalendar.Minute, 0);
                cl.Set(JavaGregorianCalendar.HourOfDay, 0);
                cl.Set(JavaGregorianCalendar.DayOfMonth, 1);
                cl.Set(JavaGregorianCalendar.Month, mon - 1);
                cl.Set(JavaGregorianCalendar.Year, yr);
                continue;
            }
            cl.Set(JavaGregorianCalendar.Month, mon - 1);

            yr = (int)cl.Get(JavaGregorianCalendar.Year);
            t = -1;

            // 年
            if (_years.TryCeiling(yr, out ceiling))
            {
                t = yr;
                yr = ceiling;
            }
            else
            {
                return null; // 没有更多年份
            }
            if (yr != t)
            {
                cl.Set(JavaGregorianCalendar.Second, 0);
                cl.Set(JavaGregorianCalendar.Minute, 0);
                cl.Set(JavaGregorianCalendar.HourOfDay, 0);
                cl.Set(JavaGregorianCalendar.DayOfMonth, 1);
                cl.Set(JavaGregorianCalendar.Month, 0);
                cl.Set(JavaGregorianCalendar.Year, yr);
                continue;
            }
            cl.Set(JavaGregorianCalendar.Year, yr);
            return cl.TimeInMillis();
        }
    }

    /// <summary>设置小时；夏令时跳过该小时时改设下一小时。</summary>
    private static void SetCalendarHour(JavaGregorianCalendar cl, int hour)
    {
        cl.Set(JavaGregorianCalendar.HourOfDay, hour);
        if ((int)cl.Get(JavaGregorianCalendar.HourOfDay) != hour && hour != 24)
        {
            cl.Set(JavaGregorianCalendar.HourOfDay, hour + 1);
        }
    }

    private static int LastDayOfMonth(int month, int year) => month switch
    {
        1 or 3 or 5 or 7 or 8 or 10 or 12 => 31,
        2 => (year % 4 == 0 && year % 100 != 0) || year % 400 == 0 ? 29 : 28,
        4 or 6 or 9 or 11 => 30,
        _ => throw JavaRuntimeException.IllegalArgument("Illegal month number: " + month),
    };

    /// <summary>
    /// 本月 day 及之后最近的一天：「L」「L-n」存为 <c>LastDayOffsetEnd</c> 减偏移，与普通日期比较时用 Quartz 原样的换算（含它的比较方式）。
    /// </summary>
    private static bool FindSmallestDay(int day, int mon, int year, SortedIntSet set, out int result)
    {
        result = 0;
        if (set.IsEmpty)
        {
            return false;
        }
        var lastDay = LastDayOfMonth(mon, year);
        var smallestDay = int.MaxValue;
        if (set.TryCeiling(LastDayOffsetEnd - (lastDay - day), out var d))
        {
            smallestDay = d - LastDayOffsetStart + 1;
        }
        if (set.TryCeiling(day, out var first) && first < LastDayOffsetStart && first < smallestDay && first <= lastDay)
        {
            result = first;
            return true;
        }
        if (smallestDay == int.MaxValue)
        {
            return false;
        }
        result = smallestDay + lastDay - LastDayOffsetStart + 1;
        return true;
    }
}
