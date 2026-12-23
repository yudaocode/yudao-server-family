// 本文件改写自 Quartz 2.5.2（org.quartz-scheduler:quartz:2.5.2）的 org/quartz/CronExpression.java：
//
//	All content copyright Terracotta, Inc., unless otherwise indicated. All rights reserved.
//	Copyright IBM Corp. 2024, 2025
//
// Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance
// with the License. A copy of the License is in the LICENSE file of this directory, or at
// http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
// either express or implied. See the License for the specific language governing permissions and limitations
// under the License.
//
// 改写声明：yudao-server-family 项目于 2026 年由 Java 改写为 Go（getTimeAfter 及其辅助方法），Calendar 换成
// calendar.go 的宽松换算，运行时异常改为 error；改动明细与归属见同目录 NOTICE。

package job

import (
	"fmt"
	"time"
)

// NextAfter CronExpression#getNextValidTimeAfter：after 之后（不含）的下一次触发时刻，按 loc 的墙上时间计算。
// 没有更多触发时间时 ok 为 false；Quartz 计算时抛出的运行时异常（如某个字段的取值集合为空）以 error 返回。
func (c *Cron) NextAfter(after time.Time, loc *time.Location) (next time.Time, ok bool, err error) {
	defer func() {
		if r := recover(); r != nil {
			if ex, isJava := r.(javaException); isJava {
				next, ok, err = time.Time{}, false, fmt.Errorf("计算 CRON 表达式 %q 的下一次触发时间失败：%s", c.expression, ex.name)
				return
			}
			panic(r)
		}
	}()
	millis, found := c.timeAfter(after.UnixMilli(), loc)
	if !found {
		return time.Time{}, false, nil
	}
	return time.UnixMilli(millis).In(loc), true, nil
}

// FirstFire 加入或修改调度时的第一次触发：CronTriggerImpl#setStartTime 去掉毫秒，computeFirstFireTime 从前一秒起算，
// 所以含 now 所在的这一秒，此时已过，加入后立即触发。
func (c *Cron) FirstFire(now time.Time, loc *time.Location) (time.Time, bool, error) {
	return c.NextAfter(now.Truncate(time.Second).Add(-time.Second), loc)
}

// NextTimes CronUtils#getNextTimes：从 now 起连续 n 个触发时刻，没有更多时提前结束。
func (c *Cron) NextTimes(now time.Time, n int, loc *time.Location) ([]time.Time, error) {
	times := make([]time.Time, 0, min(max(n, 0), 64))
	for range n {
		next, ok, err := c.NextAfter(now, loc)
		if err != nil {
			return nil, err
		}
		if !ok {
			break
		}
		times = append(times, next)
		now = next
	}
	return times, nil
}

// timeAfter CronExpression#getTimeAfter 的逐行移植。
func (c *Cron) timeAfter(afterMillis int64, loc *time.Location) (int64, bool) {
	cl := newCalendar(loc, 0)
	// 向后移一秒，计算的是「之后」的时刻；不处理毫秒
	afterMillis += 1000
	cl.setTimeInMillis(afterMillis)
	cl.set(calMillisecond, 0)

	for {
		if cl.get(calYear) > 2999 { // 防止死循环
			return 0, false
		}

		sec := int32(cl.get(calSecond))
		minute := int32(cl.get(calMinute))

		// 秒
		if v, ok := c.seconds.ceiling(sec); ok {
			sec = v
		} else {
			sec = c.seconds.first()
			minute++
			cl.set(calMinute, int64(minute))
		}
		cl.set(calSecond, int64(sec))

		minute = int32(cl.get(calMinute))
		hr := int32(cl.get(calHourOfDay))
		t := int32(-1)

		// 分
		if v, ok := c.minutes.ceiling(minute); ok {
			t = minute
			minute = v
		} else {
			minute = c.minutes.first()
			hr++
		}
		if minute != t {
			cl.set(calSecond, 0)
			cl.set(calMinute, int64(minute))
			setCalendarHour(cl, hr)
			continue
		}
		cl.set(calMinute, int64(minute))

		hr = int32(cl.get(calHourOfDay))
		day := int32(cl.get(calDayOfMonth))
		t = -1

		// 时
		if v, ok := c.hours.ceiling(hr); ok {
			t = hr
			hr = v
		} else {
			hr = c.hours.first()
			day++
		}
		if hr != t {
			cl.set(calSecond, 0)
			cl.set(calMinute, 0)
			cl.set(calDayOfMonth, int64(day))
			setCalendarHour(cl, hr)
			continue
		}
		cl.set(calHourOfDay, int64(hr))

		day = int32(cl.get(calDayOfMonth))
		mon := int32(cl.get(calMonth)) + 1
		t = -1
		tmon := mon

		// 日
		dayOfMSpec := !c.daysOfMonth.contains(noSpecInt)
		dayOfWSpec := !c.daysOfWeek.contains(noSpecInt)
		switch {
		case dayOfMSpec && !dayOfWSpec: // 按每月第几天
			year := int32(cl.get(calYear))
			smallestDay, hasSmallest := c.findSmallestDay(day, mon, year, &c.daysOfMonth)
			weekdayDay, hasWeekday := c.findSmallestDay(day, mon, year, &c.nearestWeekdays)
			t = day
			day = -1
			if hasWeekday {
				day = weekdayDay
				tcal := newCalendar(loc, nowMillis())
				tcal.set(calSecond, 0)
				tcal.set(calMinute, 0)
				tcal.set(calHourOfDay, 0)
				tcal.set(calDayOfMonth, int64(day))
				tcal.set(calMonth, int64(mon-1))
				tcal.set(calYear, cl.get(calYear))

				ldom := lastDayOfMonth(mon, int32(cl.get(calYear)))
				dow := tcal.get(calDayOfWeek)
				switch {
				case dow == 7 && day == 1: // 周六且是 1 号
					day += 2
				case dow == 7:
					day--
				case dow == 1 && day == ldom: // 周日且是月末
					day -= 2
				case dow == 1:
					day++
				}

				tcal.set(calSecond, int64(sec))
				tcal.set(calMinute, int64(minute))
				tcal.set(calHourOfDay, int64(hr))
				tcal.set(calDayOfMonth, int64(day))
				tcal.set(calMonth, int64(mon-1))
				if tcal.timeInMillis() < afterMillis {
					day = -1
				}
			}

			needAdvance := false
			if hasSmallest {
				if day == -1 || smallestDay < day {
					day = smallestDay
					needAdvance = true
				}
			} else if day == -1 {
				day = 1
				mon++
				needAdvance = true
			}
			if needAdvance && (day != t || mon != tmon) {
				cl.set(calSecond, 0)
				cl.set(calMinute, 0)
				cl.set(calHourOfDay, 0)
				cl.set(calDayOfMonth, int64(day))
				cl.set(calMonth, int64(mon-1))
				continue
			}
		case dayOfWSpec && !dayOfMSpec: // 按星期
			if c.lastDayOfWeek { // 本月最后一个星期几
				dow := c.daysOfWeek.first()
				cDow := int32(cl.get(calDayOfWeek))
				daysToAdd := int32(0)
				if cDow < dow {
					daysToAdd = dow - cDow
				}
				if cDow > dow {
					daysToAdd = dow + (7 - cDow)
				}
				lDay := lastDayOfMonth(mon, int32(cl.get(calYear)))
				if day+daysToAdd > lDay { // 本月的已经错过
					cl.set(calSecond, 0)
					cl.set(calMinute, 0)
					cl.set(calHourOfDay, 0)
					cl.set(calDayOfMonth, 1)
					cl.set(calMonth, int64(mon))
					continue
				}
				for day+daysToAdd+7 <= lDay {
					daysToAdd += 7
				}
				day += daysToAdd
				if daysToAdd > 0 {
					cl.set(calSecond, 0)
					cl.set(calMinute, 0)
					cl.set(calHourOfDay, 0)
					cl.set(calDayOfMonth, int64(day))
					cl.set(calMonth, int64(mon-1))
					continue
				}
			} else if c.nthDayOfWeek != 0 { // 本月第 N 个星期几
				dow := c.daysOfWeek.first()
				cDow := int32(cl.get(calDayOfWeek))
				daysToAdd := int32(0)
				if cDow < dow {
					daysToAdd = dow - cDow
				} else if cDow > dow {
					daysToAdd = dow + (7 - cDow)
				}
				dayShifted := daysToAdd > 0
				day += daysToAdd
				weekOfMonth := day / 7
				if day%7 > 0 {
					weekOfMonth++
				}
				daysToAdd = (c.nthDayOfWeek - weekOfMonth) * 7
				day += daysToAdd
				if daysToAdd < 0 || day > lastDayOfMonth(mon, int32(cl.get(calYear))) {
					cl.set(calSecond, 0)
					cl.set(calMinute, 0)
					cl.set(calHourOfDay, 0)
					cl.set(calDayOfMonth, 1)
					cl.set(calMonth, int64(mon))
					continue
				} else if daysToAdd > 0 || dayShifted {
					cl.set(calSecond, 0)
					cl.set(calMinute, 0)
					cl.set(calHourOfDay, 0)
					cl.set(calDayOfMonth, int64(day))
					cl.set(calMonth, int64(mon-1))
					continue
				}
			} else {
				cDow := int32(cl.get(calDayOfWeek))
				dow := c.daysOfWeek.first()
				if v, ok := c.daysOfWeek.ceiling(cDow); ok {
					dow = v
				}
				daysToAdd := int32(0)
				if cDow < dow {
					daysToAdd = dow - cDow
				}
				if cDow > dow {
					daysToAdd = dow + (7 - cDow)
				}
				lDay := lastDayOfMonth(mon, int32(cl.get(calYear)))
				if day+daysToAdd > lDay { // 会越过月末
					cl.set(calSecond, 0)
					cl.set(calMinute, 0)
					cl.set(calHourOfDay, 0)
					cl.set(calDayOfMonth, 1)
					cl.set(calMonth, int64(mon))
					continue
				} else if daysToAdd > 0 {
					cl.set(calSecond, 0)
					cl.set(calMinute, 0)
					cl.set(calHourOfDay, 0)
					cl.set(calDayOfMonth, int64(day+daysToAdd))
					cl.set(calMonth, int64(mon-1))
					continue
				}
			}
		default:
			throwJava("UnsupportedOperationException")
		}
		cl.set(calDayOfMonth, int64(day))

		mon = int32(cl.get(calMonth)) + 1
		year := int32(cl.get(calYear))
		t = -1

		// 表达式永远不会触发时，到这里结束
		if year > c.maxYear {
			return 0, false
		}

		// 月
		if v, ok := c.months.ceiling(mon); ok {
			t = mon
			mon = v
		} else {
			mon = c.months.first()
			year++
		}
		if mon != t {
			cl.set(calSecond, 0)
			cl.set(calMinute, 0)
			cl.set(calHourOfDay, 0)
			cl.set(calDayOfMonth, 1)
			cl.set(calMonth, int64(mon-1))
			cl.set(calYear, int64(year))
			continue
		}
		cl.set(calMonth, int64(mon-1))

		year = int32(cl.get(calYear))
		t = -1

		// 年
		if v, ok := c.years.ceiling(year); ok {
			t = year
			year = v
		} else {
			return 0, false // 没有更多年份
		}
		if year != t {
			cl.set(calSecond, 0)
			cl.set(calMinute, 0)
			cl.set(calHourOfDay, 0)
			cl.set(calDayOfMonth, 1)
			cl.set(calMonth, 0)
			cl.set(calYear, int64(year))
			continue
		}
		cl.set(calYear, int64(year))
		return cl.timeInMillis(), true
	}
}

// setCalendarHour 设置小时；夏令时跳过该小时时改设下一小时。
func setCalendarHour(cl *gregorianCalendar, hour int32) {
	cl.set(calHourOfDay, int64(hour))
	if int32(cl.get(calHourOfDay)) != hour && hour != 24 {
		cl.set(calHourOfDay, int64(hour)+1)
	}
}

func lastDayOfMonth(month, year int32) int32 {
	switch month {
	case 1, 3, 5, 7, 8, 10, 12:
		return 31
	case 2:
		if (year%4 == 0 && year%100 != 0) || year%400 == 0 {
			return 29
		}
		return 28
	case 4, 6, 9, 11:
		return 30
	default:
		throwJava("IllegalArgumentException") // Illegal month number
		return 0
	}
}

// findSmallestDay 本月 day 及之后最近的一天：「L」「L-n」存为 LAST_DAY_OFFSET_END 减偏移，与普通日期比较时
// 用 Quartz 原样的换算（含它的比较方式）。
func (c *Cron) findSmallestDay(day, mon, year int32, set *intSet) (int32, bool) {
	if set.isEmpty() {
		return 0, false
	}
	lastDay := lastDayOfMonth(mon, year)
	smallestDay := int32(2147483647)
	if d, ok := set.ceiling(lastDayOffsetEnd - (lastDay - day)); ok {
		smallestDay = d - lastDayOffsetStart + 1
	}
	if first, ok := set.ceiling(day); ok && first < lastDayOffsetStart {
		if first < smallestDay && first <= lastDay {
			return first, true
		}
	}
	if smallestDay == 2147483647 {
		return 0, false
	}
	return smallestDay + lastDay - lastDayOffsetStart + 1, true
}
