package job

import "time"

// Java Calendar 的字段编号（只列 Quartz CronExpression 用到的）。
const (
	calYear = iota
	calMonth
	calDayOfMonth
	calHourOfDay
	calMinute
	calSecond
	calMillisecond
	calDayOfWeek
)

const (
	dayMillis = int64(86_400_000)
	// epochFixedDate 1970-01-01 的固定日编号（Java CalendarUtils：0001-01-01 为 1）。
	epochFixedDate = int64(719_163)
)

// gregorianCalendar 照 java.util.GregorianCalendar 的宽松模式：set 只记下字段，get、getTime 时按全部字段
// 算出时刻（月份、日、时、分、秒溢出时进位），再从时刻回算字段。墙上时间按 ZoneInfo#getOffsetsByWall 换算：
// 取最后一个「切换时刻 + 切换后偏移 <= 墙上时间」的切换后偏移，所以夏令时开始时跳过的时刻按切换前的偏移
// 解释（落到切换之后），回拨时重复的时刻取后一次。Quartz 计算的年份都在 1970 之后，不处理儒略历。
type gregorianCalendar struct {
	loc    *time.Location
	fields [7]int64 // 年、月（0 起）、日、时、分、秒、毫秒
	millis int64
	dirty  bool
}

func newCalendar(loc *time.Location, millis int64) *gregorianCalendar {
	c := &gregorianCalendar{loc: loc}
	c.setTimeInMillis(millis)
	return c
}

func (c *gregorianCalendar) setTimeInMillis(millis int64) {
	c.millis = millis
	t := time.UnixMilli(millis).In(c.loc)
	c.fields = [7]int64{int64(t.Year()), int64(t.Month()) - 1, int64(t.Day()), int64(t.Hour()), int64(t.Minute()),
		int64(t.Second()), int64(t.Nanosecond() / 1_000_000)}
	c.dirty = false
}

func (c *gregorianCalendar) set(field int, value int64) {
	c.fields[field] = value
	c.dirty = true
}

func (c *gregorianCalendar) complete() {
	if c.dirty {
		c.setTimeInMillis(c.computeTime())
	}
}

func (c *gregorianCalendar) get(field int) int64 {
	c.complete()
	if field == calDayOfWeek {
		return int64(time.UnixMilli(c.millis).In(c.loc).Weekday()) + 1 // Calendar.SUNDAY = 1
	}
	return c.fields[field]
}

func (c *gregorianCalendar) timeInMillis() int64 {
	if c.dirty {
		return c.computeTime()
	}
	return c.millis
}

// computeTime GregorianCalendar#computeTime 的宽松换算（整数运算与 Java long 一样按补码溢出）。
func (c *gregorianCalendar) computeTime() int64 {
	year := c.fields[calYear]
	month := c.fields[calMonth]
	year += floorDiv(month, 12)
	month = floorMod(month, 12)
	fixedDate := fixedDateOf(year, month+1) + c.fields[calDayOfMonth] - 1
	timeOfDay := ((c.fields[calHourOfDay]*60+c.fields[calMinute])*60+c.fields[calSecond])*1000 + c.fields[calMillisecond]
	fixedDate += timeOfDay / dayMillis
	timeOfDay %= dayMillis
	for timeOfDay < 0 {
		timeOfDay += dayMillis
		fixedDate--
	}
	wall := (fixedDate-epochFixedDate)*dayMillis + timeOfDay
	return wall - wallOffsetMillis(c.loc, wall)
}

// fixedDateOf 公历 year 年 month（1 起）月 1 日的固定日编号。
func fixedDateOf(year, month int64) int64 {
	prev := year - 1
	days := 365*prev + floorDiv(prev, 4) - floorDiv(prev, 100) + floorDiv(prev, 400) + (367*month-362)/12
	if month > 2 {
		if isLeap(year) {
			days--
		} else {
			days -= 2
		}
	}
	return days + 1
}

func isLeap(year int64) bool {
	return floorMod(year, 4) == 0 && (floorMod(year, 100) != 0 || floorMod(year, 400) == 0)
}

func floorDiv(a, b int64) int64 {
	q := a / b
	if (a%b != 0) && ((a < 0) != (b < 0)) {
		q--
	}
	return q
}

func floorMod(a, b int64) int64 {
	return a - floorDiv(a, b)*b
}

// wallOffsetMillis 墙上时间 wall（按 UTC 解释的毫秒）对应的总偏移：最后一个满足「切换时刻 + 切换后偏移 <= wall」
// 的时段的偏移（Java ZoneInfo#getTransitionIndex 的 WALL_TIME）。从 wall 之前两天的时段起向后找，
// 任何时区的偏移都不超过一天，起点所在的时段一定满足条件。
func wallOffsetMillis(loc *time.Location, wall int64) int64 {
	t := time.UnixMilli(wall - 2*dayMillis).In(loc)
	_, offset := t.Zone()
	for range 16 {
		_, end := t.ZoneBounds()
		if end.IsZero() {
			break
		}
		next := end.In(loc)
		_, nextOffset := next.Zone()
		if end.UnixMilli()+int64(nextOffset)*1000 > wall {
			break
		}
		t, offset = next, nextOffset
	}
	return int64(offset) * 1000
}
