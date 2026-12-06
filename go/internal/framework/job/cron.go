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
// 改写声明：yudao-server-family 项目于 2026 年由 Java 改写为 Go（解析、校验部分），并为年份字段的展开加了上限；
// 改动明细与归属见同目录 NOTICE。

// Package job 定时任务的框架能力，对应 Java yudao-spring-boot-starter-job：处理器接口、Cron 表达式与本地调度器。
//
// Cron 表达式移植自 Quartz 2.5.2 的 org.quartz.CronExpression（Apache-2.0，见同目录 LICENSE、NOTICE），校验与下一次触发时间
// 与 Java 逐条一致（testdata 的差分样本），包括它的已知怪癖：月份与星期名称之后的步长被忽略、跨界范围、
// 「L」「W」「#」的组合、99 与 98 被当作「*」与「?」的标记、夏令时切换时按 Java Calendar 的宽松换算。
package job

import (
	"errors"
	"fmt"
	"math"
	"slices"
	"time"
)

// 字段类型，与 Quartz 的常量一致。
const (
	fieldSecond = iota
	fieldMinute
	fieldHour
	fieldDayOfMonth
	fieldMonth
	fieldDayOfWeek
	fieldYear
)

const (
	allSpecInt         = 99 // '*'
	noSpecInt          = 98 // '?'
	maxLastDayOffset   = 30
	lastDayOffsetStart = 32                                    // "L-30"
	lastDayOffsetEnd   = lastDayOffsetStart + maxLastDayOffset // "L"
)

var (
	monthMap = map[string]int32{"JAN": 0, "FEB": 1, "MAR": 2, "APR": 3, "MAY": 4, "JUN": 5, "JUL": 6, "AUG": 7,
		"SEP": 8, "OCT": 9, "NOV": 10, "DEC": 11}
	dayMap = map[string]int32{"SUN": 1, "MON": 2, "TUE": 3, "WED": 4, "THU": 5, "FRI": 6, "SAT": 7}

	// maxYear CronExpression.MAX_YEAR：类加载时的当前年份加 100，默认的年份字段到此为止。
	maxYear = int32(time.Now().Year() + 100)

	// nowMillis 计算「W」时 Quartz 用 Calendar.getInstance() 取当前时刻，未清零的毫秒参与比较。
	nowMillis = func() int64 { return time.Now().UnixMilli() }
)

// ErrInvalidCron 表达式不能解析（Quartz ParseException）。
var ErrInvalidCron = errors.New("CRON 表达式不正确")

// intSet Java TreeSet<Integer> 用到的操作。
type intSet struct{ values []int32 }

func (s *intSet) add(v int32) {
	i, found := slices.BinarySearch(s.values, v)
	if !found {
		s.values = slices.Insert(s.values, i, v)
	}
}

func (s *intSet) contains(v int32) bool {
	_, found := slices.BinarySearch(s.values, v)
	return found
}

func (s *intSet) isEmpty() bool { return len(s.values) == 0 }

func (s *intSet) first() int32 {
	if len(s.values) == 0 {
		throwJava("NoSuchElementException")
	}
	return s.values[0]
}

func (s *intSet) last() int32 {
	if len(s.values) == 0 {
		throwJava("NoSuchElementException")
	}
	return s.values[len(s.values)-1]
}

// ceiling 不小于 v 的最小值（tailSet(v).first()）。
func (s *intSet) ceiling(v int32) (int32, bool) {
	i, _ := slices.BinarySearch(s.values, v)
	if i < len(s.values) {
		return s.values[i], true
	}
	return 0, false
}

// Cron 解析后的 Quartz Cron 表达式。
type Cron struct {
	expression      string
	seconds         intSet
	minutes         intSet
	hours           intSet
	daysOfMonth     intSet
	nearestWeekdays intSet
	months          intSet
	daysOfWeek      intSet
	years           intSet
	lastDayOfWeek   bool
	nthDayOfWeek    int32
	maxYear         int32
	expandSteps     int64 // 解析时已展开的迭代次数（全表达式累计，见 maxExpandSteps）
}

// ValidCron CronExpression#isValidExpression。
func ValidCron(expression string) bool {
	_, err := ParseCron(expression)
	return err == nil
}

// ParseCron new CronExpression(expression)：先按 Locale.US 转大写再解析，不能解析时返回 ErrInvalidCron。
// 长度超过 maxExpressionLength 字节时不分词、直接按不正确拒绝（go/AGENTS.md 第 13 节）。
func ParseCron(expression string) (cron *Cron, err error) {
	if len(expression) > maxExpressionLength {
		return nil, ErrInvalidCron
	}
	cron = &Cron{expression: expression, maxYear: maxYear}
	defer func() {
		if r := recover(); r != nil {
			switch r.(type) {
			case parseError, javaException:
				cron, err = nil, ErrInvalidCron
			default:
				panic(r)
			}
		}
	}()
	cron.buildExpression(javaUpperUS(expression))
	return cron, nil
}

// String 原始表达式。
func (c *Cron) String() string { return c.expression }

func (c *Cron) set(field int) *intSet {
	switch field {
	case fieldSecond:
		return &c.seconds
	case fieldMinute:
		return &c.minutes
	case fieldHour:
		return &c.hours
	case fieldDayOfMonth:
		return &c.daysOfMonth
	case fieldMonth:
		return &c.months
	case fieldDayOfWeek:
		return &c.daysOfWeek
	default:
		return &c.years
	}
}

func (c *Cron) buildExpression(expression jstr) {
	exprOn := fieldSecond
	tokens := expression.tokens(" \t")
	if len(tokens) > 7 {
		throwParse("Invalid expression has too many terms")
	}
	for _, token := range tokens {
		if exprOn > fieldYear {
			break
		}
		expr := token.trim()
		if exprOn == fieldDayOfWeek && expr.indexOf('L', 0) != -1 && len(expr) > 1 && expr.indexOf(',', 0) != -1 {
			throwParse("Support for specifying 'L' with other days of the week is not implemented")
		}
		if exprOn == fieldDayOfWeek && expr.indexOf('#', 0) != -1 && expr.indexOf('#', expr.indexOf('#', 0)+1) != -1 {
			throwParse("Support for specifying multiple \"nth\" days is not implemented.")
		}
		for _, v := range expr.tokens(",") {
			c.storeExpressionVals(0, v, exprOn)
		}
		exprOn++
	}
	if exprOn <= fieldDayOfWeek {
		throwParse("Unexpected end of expression.")
	}
	if exprOn <= fieldYear {
		c.storeExpressionVals(0, jstr{'*'}, fieldYear)
	}
	dayOfMSpec := !c.daysOfMonth.contains(noSpecInt)
	dayOfWSpec := !c.daysOfWeek.contains(noSpecInt)
	if (!dayOfMSpec || dayOfWSpec) && (!dayOfWSpec || dayOfMSpec) {
		throwParse("Support for specifying both a day-of-week AND a day-of-month parameter is not implemented.")
	}
}

func skipWhiteSpace(i int, s jstr) int {
	for i < len(s) && (s[i] == ' ' || s[i] == '\t') {
		i++
	}
	return i
}

func (c *Cron) storeExpressionVals(pos int, s jstr, typ int) int {
	incr := int32(0)
	i := skipWhiteSpace(pos, s)
	if i >= len(s) {
		return i
	}
	ch := s.charAt(i)
	if ch >= 'A' && ch <= 'Z' && !s.equals("L") && !s.equals("LW") && !s.isLastDayToken() {
		sub := s.substring(i, i+3).String()
		sval, eval := int32(-1), int32(-1)
		switch typ {
		case fieldMonth:
			sval = monthNumber(sub) + 1
			if sval <= 0 {
				throwParse("Invalid Month value: '" + sub + "'")
			}
			if len(s) > i+3 {
				ch = s.charAt(i + 3)
				if ch == '-' {
					i += 4
					sub = s.substring(i, i+3).String()
					eval = monthNumber(sub) + 1
					if eval <= 0 {
						throwParse("Invalid Month value: '" + sub + "'")
					}
				}
			}
		case fieldDayOfWeek:
			sval = dayOfWeekNumber(sub)
			if sval < 0 {
				throwParse("Invalid Day-of-Week value: '" + sub + "'")
			}
			if len(s) > i+3 {
				ch = s.charAt(i + 3)
				switch ch {
				case '-':
					i += 4
					sub = s.substring(i, i+3).String()
					eval = dayOfWeekNumber(sub)
					if eval < 0 {
						throwParse("Invalid Day-of-Week value: '" + sub + "'")
					}
				case '#':
					i += 4
					c.nthDayOfWeek = parseNth(s, i)
				case 'L':
					c.lastDayOfWeek = true
					i++
				}
			}
		default:
			throwParse("Illegal characters for this position: '" + sub + "'")
		}
		if eval != -1 {
			incr = 1
		}
		c.addToSet(sval, eval, incr, typ)
		return i + 3
	}

	if ch == '?' {
		i++
		if i+1 < len(s) && s.charAt(i) != ' ' && s.charAt(i+1) != '\t' {
			throwParse("Illegal character after '?'")
		}
		if typ != fieldDayOfWeek && typ != fieldDayOfMonth {
			throwParse("'?' can only be specified for Day-of-Month or Day-of-Week.")
		}
		if typ == fieldDayOfWeek && !c.daysOfMonth.isEmpty() && c.daysOfMonth.last() == noSpecInt {
			throwParse("'?' can only be specified for Day-of-Month -OR- Day-of-Week.")
		}
		c.addToSet(noSpecInt, -1, 0, typ)
		return i
	}

	if ch == '*' || ch == '/' {
		if ch == '*' && i+1 >= len(s) {
			c.addToSet(allSpecInt, -1, incr, typ)
			return i + 1
		} else if ch == '/' && (i+1 >= len(s) || s.charAt(i+1) == ' ' || s.charAt(i+1) == '\t') {
			throwParse("'/' must be followed by an integer.")
		} else if ch == '*' {
			i++
		}
		ch = s.charAt(i)
		if ch == '/' {
			i++
			if i >= len(s) {
				throwParse("Unexpected end of string.")
			}
			incr = getNumericValue(s, i)
			i++
			if incr > 10 {
				i++
			}
			checkIncrementRange(incr, typ)
		} else {
			incr = 1
		}
		c.addToSet(allSpecInt, -1, incr, typ)
		return i
	} else if ch == 'L' {
		if typ < fieldDayOfMonth {
			throwParse("'L' not expected in seconds, minutes or hours fields.")
		}
		i++
		if typ == fieldDayOfWeek {
			c.addToSet(7, 7, 0, typ)
		}
		if typ == fieldDayOfMonth {
			dom := int32(lastDayOffsetEnd)
			nearestWeekday := false
			if len(s) > i {
				ch = s.charAt(i)
				if ch == '-' {
					value, next := getValue(0, s, i+1)
					if value > maxLastDayOffset {
						throwParse(fmt.Sprintf("Offset from last day must be <= %d", maxLastDayOffset))
					}
					dom -= value
					i = next
				}
				if len(s) > i {
					ch = s.charAt(i)
					if ch == 'W' {
						nearestWeekday = true
						i++
					}
				}
			}
			c.expand(1)
			if nearestWeekday {
				c.nearestWeekdays.add(dom)
			} else {
				c.daysOfMonth.add(dom)
			}
		}
		return i
	} else if ch >= '0' && ch <= '9' {
		val := javaParseInt(valueOfChar(ch))
		i++
		if i >= len(s) {
			c.addToSet(val, -1, -1, typ)
		} else {
			ch = s.charAt(i)
			if ch >= '0' && ch <= '9' {
				val, i = getValue(val, s, i)
			}
			return c.checkNext(i, s, val, typ)
		}
	} else {
		throwParse("Unexpected character")
	}
	return i
}

// parseNth 「#」之后到结尾按 Integer#parseInt 取第几个，必须在 1 到 5 之间。
func parseNth(s jstr, i int) (nth int32) {
	defer func() {
		if r := recover(); r != nil {
			if _, ok := r.(javaException); !ok {
				panic(r)
			}
			throwParse("A numeric value between 1 and 5 must follow the '#' option")
		}
	}()
	nth = javaParseInt(s.substring(i, len(s)))
	if nth < 1 || nth > 5 {
		throwParse("A numeric value between 1 and 5 must follow the '#' option")
	}
	return nth
}

func checkIncrementRange(incr int32, typ int) {
	switch {
	case incr > 59 && (typ == fieldSecond || typ == fieldMinute):
		throwParse("Increment >= 60")
	case incr > 23 && typ == fieldHour:
		throwParse("Increment >= 24")
	case incr > 31 && typ == fieldDayOfMonth:
		throwParse("Increment >= 31")
	case incr > 7 && typ == fieldDayOfWeek:
		throwParse("Increment >= 7")
	case incr > 12 && typ == fieldMonth:
		throwParse("Increment >= 12")
	}
}

func (c *Cron) checkNext(pos int, s jstr, val int32, typ int) int {
	end := int32(-1)
	i := pos
	if i >= len(s) {
		c.addToSet(val, end, -1, typ)
		return i
	}
	ch := s.charAt(pos)
	switch ch {
	case 'L':
		if typ != fieldDayOfWeek {
			throwParse("'L' option is not valid here.")
		}
		if val < 1 || val > 7 {
			throwParse("Day-of-Week values must be between 1 and 7")
		}
		c.lastDayOfWeek = true
		c.expand(1)
		c.set(typ).add(val)
		return i + 1
	case 'W':
		if typ != fieldDayOfMonth {
			throwParse("'W' option is not valid here.")
		}
		if val > 31 {
			throwParse("The 'W' option does not make sense with values larger than 31 (max number of days in a month)")
		}
		c.expand(1)
		c.nearestWeekdays.add(val)
		return i + 1
	case '#':
		if typ != fieldDayOfWeek {
			throwParse("'#' option is not valid here.")
		}
		i++
		c.nthDayOfWeek = parseNth(s, i)
		c.expand(1)
		c.set(typ).add(val)
		return i + 1
	case '-':
		i++
		ch = s.charAt(i)
		v := javaParseInt(valueOfChar(ch))
		end = v
		i++
		if i >= len(s) {
			c.addToSet(val, end, 1, typ)
			return i
		}
		ch = s.charAt(i)
		if ch >= '0' && ch <= '9' {
			end, i = getValue(v, s, i)
		}
		if i < len(s) && s.charAt(i) == '/' {
			i++
			ch = s.charAt(i)
			v2 := javaParseInt(valueOfChar(ch))
			i++
			if i >= len(s) {
				c.addToSet(val, end, v2, typ)
				return i
			}
			ch = s.charAt(i)
			if ch >= '0' && ch <= '9' {
				v3, next := getValue(v2, s, i)
				c.addToSet(val, end, v3, typ)
				return next
			}
			c.addToSet(val, end, v2, typ)
			return i
		}
		c.addToSet(val, end, 1, typ)
		return i
	case '/':
		if i+1 >= len(s) || s.charAt(i+1) == ' ' || s.charAt(i+1) == '\t' {
			throwParse("'/' must be followed by an integer.")
		}
		i++
		ch = s.charAt(i)
		v2 := javaParseInt(valueOfChar(ch))
		i++
		if i >= len(s) {
			checkIncrementRange(v2, typ)
			c.addToSet(val, end, v2, typ)
			return i
		}
		ch = s.charAt(i)
		if ch >= '0' && ch <= '9' {
			v3, next := getValue(v2, s, i)
			checkIncrementRange(v3, typ)
			c.addToSet(val, end, v3, typ)
			return next
		}
		throwParse("Unexpected character after '/'")
	}
	c.addToSet(val, end, 0, typ)
	return i + 1
}

func (c *Cron) addToSet(val, end, incr int32, typ int) {
	set := c.set(typ)
	switch typ {
	case fieldSecond, fieldMinute:
		if (val < 0 || val > 59 || end > 59) && val != allSpecInt {
			throwParse("Minute and Second values must be between 0 and 59")
		}
	case fieldHour:
		if (val < 0 || val > 23 || end > 23) && val != allSpecInt {
			throwParse("Hour values must be between 0 and 23")
		}
	case fieldDayOfMonth:
		if (val < 1 || val > 31 || end > 31) && val != allSpecInt && val != noSpecInt {
			throwParse("Day of month values must be between 1 and 31")
		}
	case fieldMonth:
		if (val < 1 || val > 12 || end > 12) && val != allSpecInt {
			throwParse("Month values must be between 1 and 12")
		}
	case fieldDayOfWeek:
		if (val == 0 || val > 7 || end > 7) && val != allSpecInt && val != noSpecInt {
			throwParse("Day-of-Week values must be between 1 and 7")
		}
	}

	if (incr == 0 || incr == -1) && val != allSpecInt {
		c.expand(1)
		if typ == fieldYear && val > maxRelevantYear {
			set.add(yearBeyond) // 单个年份同样记为哨兵（见 maxRelevantYear）
		} else if val != -1 {
			set.add(val)
		} else {
			set.add(noSpecInt)
		}
		return
	}

	startAt, stopAt := val, end
	if val == allSpecInt && incr <= 0 {
		incr = 1
		set.add(allSpecInt) // 标记，同时照常填值
	}
	switch typ {
	case fieldSecond, fieldMinute:
		stopAt, startAt = defaultRange(stopAt, startAt, 59, 0)
	case fieldHour:
		stopAt, startAt = defaultRange(stopAt, startAt, 23, 0)
	case fieldDayOfMonth:
		stopAt, startAt = defaultRange(stopAt, startAt, 31, 1)
	case fieldMonth:
		stopAt, startAt = defaultRange(stopAt, startAt, 12, 1)
	case fieldDayOfWeek:
		stopAt, startAt = defaultRange(stopAt, startAt, 7, 1)
	case fieldYear:
		stopAt, startAt = defaultRange(stopAt, startAt, c.maxYear, 1970)
	}

	// 范围的终点小于起点时跨界：加上该字段的最大值，再取模
	maxValue := int32(-1)
	if stopAt < startAt {
		switch typ {
		case fieldSecond, fieldMinute:
			maxValue = 60
		case fieldHour:
			maxValue = 24
		case fieldMonth:
			maxValue = 12
		case fieldDayOfWeek:
			maxValue = 7
		case fieldDayOfMonth:
			maxValue = 31
		default:
			throwJava("IllegalArgumentException") // Start year must be less than stop year
		}
		stopAt += maxValue
	}
	// int 运算：步长很大时与 Java 一样溢出回绕。年份字段的取值范围不受校验（Quartz 只校验其它字段），
	// 「1970-2147483647」或大步长回绕会让 Java 展开数十亿次乃至不终止，这里按 expandYear 有界展开。
	// 每轮按 Java 这段循环的迭代次数计入全表达式的预算（年份跳过的区间按跳过的次数计）。
	for i := startAt; i <= stopAt; {
		if typ == fieldYear {
			next, done, n := c.expandYear(i, stopAt, incr)
			c.expand(n)
			if done {
				return
			}
			i = next
			continue
		}
		c.expand(1)
		if maxValue == -1 {
			set.add(i)
		} else {
			i2 := i % maxValue
			if i2 == 0 && (typ == fieldMonth || typ == fieldDayOfWeek || typ == fieldDayOfMonth) {
				i2 = maxValue
			}
			set.add(i2)
		}
		i += incr
	}
}

// maxExpressionLength 解析的表达式长度上限（字节）。Quartz 不限长度；infra_job.cron_expression 是 varchar(32)，
// 远超它的表达式 Java 能解析时同样在写库时失败（系统异常）。这里先于分词拒绝，分词与逐段校验的工作量随之有界。
const maxExpressionLength = 64 << 10

// maxExpandSteps 整个表达式解析时展开的迭代上限（按 Java 循环的迭代次数，单个取值计 1 次），各字段、各段累计；
// 「L」「W」「#」等不经 addToSet 的日历取值同样每个计 1 次。
// 单段合法字段（秒到星期，含跨界与步长回绕）不超过几百次，年份段不超过约一千次；超过上限的年份表达式 Java 需要
// 同样多次 TreeSet 插入（实测 1970-2147483647 等耗尽 256 MB 堆，回绕的不终止），逗号连接的大量小段在 Java
// 同样逐个插入、耗时随长度增长。这里一律按「表达式不正确」拒绝（go/AGENTS.md 第 13 节）。
const maxExpandSteps = 1 << 20

// expand 计入展开的迭代次数，超过 maxExpandSteps 时按表达式不正确拒绝。
func (c *Cron) expand(n int64) {
	if c.expandSteps += n; c.expandSteps > maxExpandSteps {
		throwParse("Expression expands too many values")
	}
}

// maxRelevantYear getTimeAfter 每轮先判断年份大于 2999 即返回 null，大于它的取值只经 tailSet(year).first() 取出后
// 设进 Calendar、下一轮即返回 null：取哪一个结果都相同，所以统一记为哨兵 yearBeyond，不保存原值。原值超过约
// 2.92 亿年时 Java 的毫秒数 long 溢出、结果取决于回绕（实测样本都返回 null），这里一律视同不再触发。
// 年份字段的查询值（Calendar.YEAR）总是正数，不大于 0 的取值永远用不到。
const (
	maxRelevantYear = 2999
	yearBeyond      = maxRelevantYear + 1
)

// expandYear 年份字段展开循环的一段，与 Java 的 `for (i = startAt; i <= stopAt; i += incr)` 结果等价：
// 1..2999 的取值照常加入；大于 2999 的一段记为哨兵，直接跳到这一段最后一个不大于 stopAt 的值再加步长（回绕或结束）；
// 不大于 0 的一段整段跳过（不会溢出）。返回下一轮的 i、done 表示循环结束、n 为这一段相当于 Java 的迭代次数。
func (c *Cron) expandYear(i, stopAt, incr int32) (next int32, done bool, n int64) {
	switch {
	case i <= 0:
		// 跳到第一个不小于 1 的值：i + k*incr ≤ incr，不会溢出
		k := (1 - int64(i) + int64(incr) - 1) / int64(incr)
		return int32(int64(i) + k*int64(incr)), false, k
	case i > maxRelevantYear:
		c.years.add(yearBeyond)
		k := (int64(stopAt) - int64(i)) / int64(incr)
		after := int64(i) + (k+1)*int64(incr)
		if after > math.MaxInt32 {
			return int32(after), false, k + 1 // int 溢出回绕为负数，Java 继续循环
		}
		return 0, true, k + 1
	default:
		c.years.add(i)
		return i + incr, false, 1 // i ≤ 2999、incr ≤ MaxInt32：int32 加法与 Java 一样回绕
	}
}

func defaultRange(stopAt, startAt, stopDefault, startDefault int32) (int32, int32) {
	if stopAt == -1 {
		stopAt = stopDefault
	}
	if startAt == -1 || startAt == allSpecInt {
		startAt = startDefault
	}
	return stopAt, startAt
}

// getValue 从 i 起读连续的 ASCII 数字，拼在 v 之后按 Integer#parseInt 取值；返回值与之后的位置
// （读到结尾时位置为长度加一，同 Quartz）。
func getValue(v int32, s jstr, i int) (int32, int) {
	ch := s.charAt(i)
	var digits jstr
	for _, b := range []byte(fmt.Sprint(v)) {
		digits = append(digits, uint16(b))
	}
	for ch >= '0' && ch <= '9' {
		digits = append(digits, ch)
		i++
		if i >= len(s) {
			break
		}
		ch = s.charAt(i)
	}
	pos := i
	if i >= len(s) {
		pos = i + 1
	}
	return javaParseInt(digits), pos
}

// getNumericValue 「*/」之后到结尾按 Integer#parseInt 取值（Quartz 的 findNextWhiteSpace 条件恒真，总是取到结尾）。
func getNumericValue(s jstr, i int) int32 {
	return javaParseInt(s.substring(i, len(s)))
}

func monthNumber(s string) int32 {
	if v, ok := monthMap[s]; ok {
		return v
	}
	return -1
}

func dayOfWeekNumber(s string) int32 {
	if v, ok := dayMap[s]; ok {
		return v
	}
	return -1
}
