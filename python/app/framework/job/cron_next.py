"""Cron 表达式下一次触发时间的计算，移植自 Quartz 2.5.2 的 org.quartz.CronExpression#getTimeAfter。

本文件改写自 Quartz 2.5.2（org.quartz-scheduler:quartz:2.5.2）的 org/quartz/CronExpression.java：

    All content copyright Terracotta, Inc., unless otherwise indicated. All rights reserved.
    Copyright IBM Corp. 2024, 2025

Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance
with the License. A copy of the License is in the LICENSE file of this directory, or at
http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the specific language governing permissions and limitations
under the License.

改写声明：本文件已修改。yudao-server-family 项目于 2026 年由 Java 改为 Python（参照同项目的 Go 移植；
getTimeAfter 及其辅助方法），Calendar 换成 gregorian.py 的宽松换算，运行时异常以 `JavaRuntimeError` 抛出
（由 `CronExpression.next_after` 转成 `CronEvaluationError`）；改动明细与归属见同目录 NOTICE。
"""

import time
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from app.framework.job import gregorian as cal
from app.framework.job.strings import JavaRuntimeError, java_div, java_mod

if TYPE_CHECKING:
    from app.framework.job.cron import CronExpression, IntSet

_NO_SPEC_INT = 98
_LAST_DAY_OFFSET_START = 32
_LAST_DAY_OFFSET_END = 62
_INT_MAX = 2147483647


def now_millis() -> int:
    """计算「W」时 Quartz 用 `Calendar.getInstance()` 取当前时刻，未清零的毫秒参与比较。"""
    return time.time_ns() // 1_000_000


def _set_calendar_hour(cl: cal.GregorianCalendar, hour: int) -> None:
    """设置小时；夏令时跳过该小时时改设下一小时。"""
    cl.set(cal.HOUR_OF_DAY, hour)
    if cl.get(cal.HOUR_OF_DAY) != hour and hour != 24:
        cl.set(cal.HOUR_OF_DAY, hour + 1)


def _last_day_of_month(month: int, year: int) -> int:
    if month in (1, 3, 5, 7, 8, 10, 12):
        return 31
    if month == 2:
        if (java_mod(year, 4) == 0 and java_mod(year, 100) != 0) or java_mod(year, 400) == 0:
            return 29
        return 28
    if month in (4, 6, 9, 11):
        return 30
    raise JavaRuntimeError("java.lang.IllegalArgumentException")  # Illegal month number


def _find_smallest_day(day: int, mon: int, year: int, values: "IntSet") -> int | None:
    """本月 day 及之后最近的一天。

    「L」「L-n」存为 LAST_DAY_OFFSET_END 减偏移，与普通日期比较时用 Quartz 原样的换算（含它的比较方式）。
    """
    if values.is_empty():
        return None
    last_day = _last_day_of_month(mon, year)
    smallest_day = _INT_MAX
    found = values.ceiling(_LAST_DAY_OFFSET_END - (last_day - day))
    if found is not None:
        smallest_day = found - _LAST_DAY_OFFSET_START + 1
    first = values.ceiling(day)
    if first is not None and first < _LAST_DAY_OFFSET_START and first < smallest_day and first <= last_day:
        return first
    if smallest_day == _INT_MAX:
        return None
    return smallest_day + last_day - _LAST_DAY_OFFSET_START + 1


def _midnight(cl: cal.GregorianCalendar, day: int, month_zero_based: int) -> None:
    cl.set(cal.SECOND, 0)
    cl.set(cal.MINUTE, 0)
    cl.set(cal.HOUR_OF_DAY, 0)
    cl.set(cal.DAY_OF_MONTH, day)
    cl.set(cal.MONTH, month_zero_based)


def get_time_after(cron: "CronExpression", after_millis: int, zone: ZoneInfo) -> int | None:
    """`CronExpression#getTimeAfter` 的逐行移植：after_millis 之后（不含）的下一次触发毫秒时间戳。"""
    cl = cal.GregorianCalendar(zone, 0)
    # 向后移一秒，计算的是「之后」的时刻；不处理毫秒
    after_millis += 1000
    cl.set_time_in_millis(after_millis)
    cl.set(cal.MILLISECOND, 0)

    while True:
        if cl.get(cal.YEAR) > 2999:  # 防止死循环
            return None

        sec = cl.get(cal.SECOND)
        minute = cl.get(cal.MINUTE)

        # 秒
        found = cron.seconds.ceiling(sec)
        if found is not None:
            sec = found
        else:
            sec = cron.seconds.first()
            minute += 1
            cl.set(cal.MINUTE, minute)
        cl.set(cal.SECOND, sec)

        minute = cl.get(cal.MINUTE)
        hr = cl.get(cal.HOUR_OF_DAY)
        t = -1

        # 分
        found = cron.minutes.ceiling(minute)
        if found is not None:
            t = minute
            minute = found
        else:
            minute = cron.minutes.first()
            hr += 1
        if minute != t:
            cl.set(cal.SECOND, 0)
            cl.set(cal.MINUTE, minute)
            _set_calendar_hour(cl, hr)
            continue
        cl.set(cal.MINUTE, minute)

        hr = cl.get(cal.HOUR_OF_DAY)
        day = cl.get(cal.DAY_OF_MONTH)
        t = -1

        # 时
        found = cron.hours.ceiling(hr)
        if found is not None:
            t = hr
            hr = found
        else:
            hr = cron.hours.first()
            day += 1
        if hr != t:
            cl.set(cal.SECOND, 0)
            cl.set(cal.MINUTE, 0)
            cl.set(cal.DAY_OF_MONTH, day)
            _set_calendar_hour(cl, hr)
            continue
        cl.set(cal.HOUR_OF_DAY, hr)

        day = cl.get(cal.DAY_OF_MONTH)
        mon = cl.get(cal.MONTH) + 1
        t = -1
        tmon = mon

        # 日
        day_of_m_spec = not cron.days_of_month.contains(_NO_SPEC_INT)
        day_of_w_spec = not cron.days_of_week.contains(_NO_SPEC_INT)
        if day_of_m_spec and not day_of_w_spec:  # 按每月第几天
            year = cl.get(cal.YEAR)
            smallest_day = _find_smallest_day(day, mon, year, cron.days_of_month)
            weekday_day = _find_smallest_day(day, mon, year, cron.nearest_weekdays)
            t = day
            day = -1
            if weekday_day is not None:
                day = weekday_day
                tcal = cal.GregorianCalendar(zone, now_millis())
                tcal.set(cal.SECOND, 0)
                tcal.set(cal.MINUTE, 0)
                tcal.set(cal.HOUR_OF_DAY, 0)
                tcal.set(cal.DAY_OF_MONTH, day)
                tcal.set(cal.MONTH, mon - 1)
                tcal.set(cal.YEAR, cl.get(cal.YEAR))

                ldom = _last_day_of_month(mon, cl.get(cal.YEAR))
                dow = tcal.get(cal.DAY_OF_WEEK)
                if dow == 7 and day == 1:  # 周六且是 1 号
                    day += 2
                elif dow == 7:
                    day -= 1
                elif dow == 1 and day == ldom:  # 周日且是月末
                    day -= 2
                elif dow == 1:
                    day += 1

                tcal.set(cal.SECOND, sec)
                tcal.set(cal.MINUTE, minute)
                tcal.set(cal.HOUR_OF_DAY, hr)
                tcal.set(cal.DAY_OF_MONTH, day)
                tcal.set(cal.MONTH, mon - 1)
                if tcal.get_time_in_millis() < after_millis:
                    day = -1

            need_advance = False
            if smallest_day is not None:
                if day == -1 or smallest_day < day:
                    day = smallest_day
                    need_advance = True
            elif day == -1:
                day = 1
                mon += 1
                need_advance = True
            if need_advance and (day != t or mon != tmon):
                _midnight(cl, day, mon - 1)
                continue
        elif day_of_w_spec and not day_of_m_spec:  # 按星期
            if cron.last_day_of_week:  # 本月最后一个星期几
                dow = cron.days_of_week.first()
                c_dow = cl.get(cal.DAY_OF_WEEK)
                days_to_add = 0
                if c_dow < dow:
                    days_to_add = dow - c_dow
                if c_dow > dow:
                    days_to_add = dow + (7 - c_dow)
                l_day = _last_day_of_month(mon, cl.get(cal.YEAR))
                if day + days_to_add > l_day:  # 本月的已经错过
                    _midnight(cl, 1, mon)
                    continue
                while day + days_to_add + 7 <= l_day:
                    days_to_add += 7
                day += days_to_add
                if days_to_add > 0:
                    _midnight(cl, day, mon - 1)
                    continue
            elif cron.nth_day_of_week != 0:  # 本月第 N 个星期几
                dow = cron.days_of_week.first()
                c_dow = cl.get(cal.DAY_OF_WEEK)
                days_to_add = 0
                if c_dow < dow:
                    days_to_add = dow - c_dow
                elif c_dow > dow:
                    days_to_add = dow + (7 - c_dow)
                day_shifted = days_to_add > 0
                day += days_to_add
                week_of_month = java_div(day, 7)
                if java_mod(day, 7) > 0:
                    week_of_month += 1
                days_to_add = (cron.nth_day_of_week - week_of_month) * 7
                day += days_to_add
                if days_to_add < 0 or day > _last_day_of_month(mon, cl.get(cal.YEAR)):
                    _midnight(cl, 1, mon)
                    continue
                if days_to_add > 0 or day_shifted:
                    _midnight(cl, day, mon - 1)
                    continue
            else:
                c_dow = cl.get(cal.DAY_OF_WEEK)
                dow = cron.days_of_week.first()
                found = cron.days_of_week.ceiling(c_dow)
                if found is not None:
                    dow = found
                days_to_add = 0
                if c_dow < dow:
                    days_to_add = dow - c_dow
                if c_dow > dow:
                    days_to_add = dow + (7 - c_dow)
                l_day = _last_day_of_month(mon, cl.get(cal.YEAR))
                if day + days_to_add > l_day:  # 会越过月末
                    _midnight(cl, 1, mon)
                    continue
                if days_to_add > 0:
                    _midnight(cl, day + days_to_add, mon - 1)
                    continue
        else:
            raise JavaRuntimeError("java.lang.UnsupportedOperationException")
        cl.set(cal.DAY_OF_MONTH, day)

        mon = cl.get(cal.MONTH) + 1
        year = cl.get(cal.YEAR)
        t = -1

        # 表达式永远不会触发时，到这里结束
        if year > cron.max_year:
            return None

        # 月
        found = cron.months.ceiling(mon)
        if found is not None:
            t = mon
            mon = found
        else:
            mon = cron.months.first()
            year += 1
        if mon != t:
            _midnight(cl, 1, mon - 1)
            cl.set(cal.YEAR, year)
            continue
        cl.set(cal.MONTH, mon - 1)

        year = cl.get(cal.YEAR)
        t = -1

        # 年
        found = cron.years.ceiling(year)
        if found is not None:
            t = year
            year = found
        else:
            return None  # 没有更多年份
        if year != t:
            _midnight(cl, 1, 0)
            cl.set(cal.YEAR, year)
            continue
        cl.set(cal.YEAR, year)
        return cl.get_time_in_millis()
