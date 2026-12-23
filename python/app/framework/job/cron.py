"""Cron 表达式的解析与校验，移植自 Quartz 2.5.2 的 org.quartz.CronExpression。

本文件改写自 Quartz 2.5.2（org.quartz-scheduler:quartz:2.5.2）的 org/quartz/CronExpression.java：

    All content copyright Terracotta, Inc., unless otherwise indicated. All rights reserved.
    Copyright IBM Corp. 2024, 2025

Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance
with the License. A copy of the License is in the LICENSE file of this directory, or at
http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the specific language governing permissions and limitations
under the License.

改写声明：本文件已修改。yudao-server-family 项目于 2026 年由 Java 改为 Python（参照同项目的 Go 移植），
并为年份字段的展开加了上限；改动明细与归属见同目录 NOTICE。

校验与下一次触发时间与 Java 逐条一致（tests/framework/job/testdata 的差分样本），包括它的已知怪癖：月份与星期名称之后的
步长被忽略、跨界范围、「L」「W」「#」的组合、99 与 98 被当作「*」与「?」的标记、夏令时切换时按 Java Calendar
的宽松换算。
"""

import time
from bisect import bisect_left
from zoneinfo import ZoneInfo

from app.framework.job import cron_next
from app.framework.job.errors import CronEvaluationError, CronParseError
from app.framework.job.strings import (
    JavaRuntimeError,
    ParseFailure,
    char_at,
    is_last_day_token,
    java_mod,
    parse_int,
    substring,
    to_int32,
    to_upper_case_us,
    tokens_blank,
    tokens_comma,
    trim,
)

# 字段类型，与 Quartz 的常量一致
SECOND = 0
MINUTE = 1
HOUR = 2
DAY_OF_MONTH = 3
MONTH = 4
DAY_OF_WEEK = 5
YEAR = 6

ALL_SPEC_INT = 99  # '*'
NO_SPEC_INT = 98  # '?'
MAX_LAST_DAY_OFFSET = 30
LAST_DAY_OFFSET_START = 32  # "L-30"
LAST_DAY_OFFSET_END = LAST_DAY_OFFSET_START + MAX_LAST_DAY_OFFSET  # "L"

_MONTH_MAP = {
    "JAN": 0,
    "FEB": 1,
    "MAR": 2,
    "APR": 3,
    "MAY": 4,
    "JUN": 5,
    "JUL": 6,
    "AUG": 7,
    "SEP": 8,
    "OCT": 9,
    "NOV": 10,
    "DEC": 11,
}
_DAY_MAP = {"SUN": 1, "MON": 2, "TUE": 3, "WED": 4, "THU": 5, "FRI": 6, "SAT": 7}

# CronExpression.MAX_YEAR：类加载时的当前年份加 100，默认的年份字段到此为止
MAX_YEAR = time.localtime().tm_year + 100

# 解析的表达式长度上限（字节）。Quartz 不限长度；infra_job.cron_expression 是 varchar(32)，远超它的表达式 Java 能解析时
# 同样在写库时失败（系统异常）。这里先于分词拒绝，分词与逐段校验的工作量随之有界。
MAX_EXPRESSION_LENGTH = 64 << 10

# 整个表达式解析时展开的迭代上限（按 Java 循环的迭代次数，单个取值计 1 次），各字段、各段累计；
# 「L」「W」「#」等不经 add_to_set 的日历取值同样每个计 1 次。
# 单段合法字段（秒到星期，含跨界与步长回绕）不超过几百次，年份段不超过约一千次；超过上限的年份表达式 Java 需要
# 同样多次 TreeSet 插入（实测 1970-2147483647 等耗尽 256 MB 堆，回绕的不终止），逗号连接的大量小段在 Java
# 同样逐个插入、耗时随长度增长。这里一律按「表达式不正确」拒绝。
MAX_EXPAND_STEPS = 1 << 20

# get_time_after 每轮先判断年份大于 2999 即返回 null，大于它的取值只经 tailSet(year).first() 取出后设进
# Calendar、下一轮即返回 null：取哪一个结果都相同，所以统一记为哨兵 YEAR_BEYOND，不保存原值。原值超过约
# 2.92 亿年时 Java 的毫秒数 long 溢出、结果取决于回绕（实测样本都返回 null），这里一律视同不再触发。
# 年份字段的查询值（Calendar.YEAR）总是正数，不大于 0 的取值永远用不到。
MAX_RELEVANT_YEAR = 2999
YEAR_BEYOND = MAX_RELEVANT_YEAR + 1


class IntSet:
    """Java `TreeSet<Integer>` 用到的操作（有序列表）。"""

    __slots__ = ("values",)

    def __init__(self) -> None:
        self.values: list[int] = []

    def add(self, value: int) -> None:
        values = self.values
        index = bisect_left(values, value)
        if index == len(values) or values[index] != value:
            values.insert(index, value)

    def contains(self, value: int) -> bool:
        index = bisect_left(self.values, value)
        return index < len(self.values) and self.values[index] == value

    def is_empty(self) -> bool:
        return not self.values

    def first(self) -> int:
        if not self.values:
            raise JavaRuntimeError("java.util.NoSuchElementException")
        return self.values[0]

    def last(self) -> int:
        if not self.values:
            raise JavaRuntimeError("java.util.NoSuchElementException")
        return self.values[-1]

    def ceiling(self, value: int) -> int | None:
        """不小于 value 的最小值（`tailSet(value).first()`），没有时为 None。"""
        index = bisect_left(self.values, value)
        return self.values[index] if index < len(self.values) else None


def is_valid_expression(expression: str) -> bool:
    """`CronExpression#isValidExpression`。"""
    try:
        CronExpression.parse(expression)
    except CronParseError:
        return False
    return True


def _month_number(value: str) -> int:
    return _MONTH_MAP.get(value, -1)


def _day_of_week_number(value: str) -> int:
    return _DAY_MAP.get(value, -1)


def _skip_white_space(i: int, s: str) -> int:
    while i < len(s) and s[i] in " \t":
        i += 1
    return i


def _check_increment_range(incr: int, field: int) -> None:
    if incr > 59 and field in (SECOND, MINUTE):
        raise ParseFailure("Increment >= 60")
    if incr > 23 and field == HOUR:
        raise ParseFailure("Increment >= 24")
    if incr > 31 and field == DAY_OF_MONTH:
        raise ParseFailure("Increment >= 31")
    if incr > 7 and field == DAY_OF_WEEK:
        raise ParseFailure("Increment >= 7")
    if incr > 12 and field == MONTH:
        raise ParseFailure("Increment >= 12")


def _get_value(v: int, s: str, i: int) -> tuple[int, int]:
    """从 i 起读连续的 ASCII 数字，拼在 v 之后按 `Integer#parseInt` 取值；返回值与之后的位置。

    读到结尾时位置为长度加一，同 Quartz。
    """
    ch = char_at(s, i)
    digits = [str(v)]
    while "0" <= ch <= "9":
        digits.append(ch)
        i += 1
        if i >= len(s):
            break
        ch = s[i]
    position = i + 1 if i >= len(s) else i
    return parse_int("".join(digits)), position


def _parse_nth(s: str, i: int) -> int:
    """「#」之后到结尾按 `Integer#parseInt` 取第几个，必须在 1 到 5 之间。"""
    message = "A numeric value between 1 and 5 must follow the '#' option"
    try:
        nth = parse_int(substring(s, i, len(s)))
    except JavaRuntimeError:
        raise ParseFailure(message) from None
    if nth < 1 or nth > 5:
        raise ParseFailure(message)
    return nth


def _default_range(stop_at: int, start_at: int, stop_default: int, start_default: int) -> tuple[int, int]:
    if stop_at == -1:
        stop_at = stop_default
    if start_at in (-1, ALL_SPEC_INT):
        start_at = start_default
    return stop_at, start_at


class CronExpression:
    """解析后的 Quartz Cron 表达式（`org.quartz.CronExpression`）。

    用 `CronExpression.parse(text)` 构造；表达式不合法时抛 `CronParseError`。
    """

    def __init__(self, expression: str) -> None:
        self.expression = expression
        self.seconds = IntSet()
        self.minutes = IntSet()
        self.hours = IntSet()
        self.days_of_month = IntSet()
        self.nearest_weekdays = IntSet()
        self.months = IntSet()
        self.days_of_week = IntSet()
        self.years = IntSet()
        self.last_day_of_week = False
        self.nth_day_of_week = 0
        self.max_year = MAX_YEAR
        self.expand_steps = 0  # 解析时已展开的迭代次数（全表达式累计，见 MAX_EXPAND_STEPS）

    def __str__(self) -> str:
        return self.expression

    def __repr__(self) -> str:
        return f"CronExpression({self.expression!r})"

    @classmethod
    def parse(cls, expression: str) -> "CronExpression":
        """`new CronExpression(expression)`：先按 `Locale.US` 转大写再解析，不能解析时抛 `CronParseError`。

        长度超过 `MAX_EXPRESSION_LENGTH` 字节时不分词、直接拒绝（python/AGENTS.md 第 13 节）。
        """
        if len(expression.encode("utf-8", "surrogatepass")) > MAX_EXPRESSION_LENGTH:
            raise CronParseError("CRON 表达式不正确：长度超过 65536 字节")
        cron = cls(expression)
        try:
            cron._build_expression(to_upper_case_us(expression))
        except ParseFailure as exc:
            raise CronParseError(exc.message) from None
        except JavaRuntimeError as exc:
            # Java 的 buildExpression 把其它运行时异常包成 ParseException
            raise CronParseError(f"Illegal cron expression format ({exc.name})") from None
        return cron

    def next_after(self, after_millis: int, zone: ZoneInfo) -> int | None:
        """`CronExpression#getNextValidTimeAfter`：after_millis（毫秒时间戳）之后（不含）的下一次触发时刻。

        按 zone 的墙上时间计算，没有更多触发时间时返回 None。Quartz 计算时抛出的运行时异常
        （如某个字段的取值集合为空）抛 `CronEvaluationError`。
        """
        try:
            return cron_next.get_time_after(self, after_millis, zone)
        except JavaRuntimeError as exc:
            raise CronEvaluationError(
                f"计算 CRON 表达式 {self.expression!r} 的下一次触发时间失败：{exc.name}"
            ) from None

    def first_fire(self, start_millis: int, zone: ZoneInfo) -> int | None:
        """`CronTriggerImpl#computeFirstFireTime`：在 start_millis 加入调度时的第一次触发。开始时间去掉毫秒，当前这一秒
        也算，因此可能已过不到一秒。"""
        return self.next_after(start_millis // 1000 * 1000 - 1000, zone)

    def next_times(self, after_millis: int, count: int, zone: ZoneInfo) -> list[int]:
        """`CronUtils#getNextTimes`：从 after_millis 起连续 count 个触发时刻，没有更多时提前结束。"""
        times: list[int] = []
        for _ in range(count):
            following = self.next_after(after_millis, zone)
            if following is None:
                break
            times.append(following)
            after_millis = following
        return times

    def field_set(self, field: int) -> IntSet:
        if field == SECOND:
            return self.seconds
        if field == MINUTE:
            return self.minutes
        if field == HOUR:
            return self.hours
        if field == DAY_OF_MONTH:
            return self.days_of_month
        if field == MONTH:
            return self.months
        if field == DAY_OF_WEEK:
            return self.days_of_week
        return self.years

    def _expand(self, n: int) -> None:
        """计入展开的迭代次数，超过 `MAX_EXPAND_STEPS` 时按表达式不正确拒绝。"""
        self.expand_steps += n
        if self.expand_steps > MAX_EXPAND_STEPS:
            raise ParseFailure("Expression expands too many values")

    def _build_expression(self, expression: str) -> None:
        expr_on = SECOND
        tokens = tokens_blank(expression)
        if len(tokens) > 7:
            raise ParseFailure("Invalid expression has too many terms")
        for token in tokens:
            if expr_on > YEAR:
                break
            expr = trim(token)
            if expr_on == DAY_OF_WEEK and "L" in expr and len(expr) > 1 and "," in expr:
                raise ParseFailure("Support for specifying 'L' with other days of the week is not implemented")
            first_hash = expr.find("#")
            if expr_on == DAY_OF_WEEK and first_hash != -1 and expr.find("#", first_hash + 1) != -1:
                raise ParseFailure('Support for specifying multiple "nth" days is not implemented.')
            for value in tokens_comma(expr):
                self._store_expression_vals(0, value, expr_on)
            expr_on += 1
        if expr_on <= DAY_OF_WEEK:
            raise ParseFailure("Unexpected end of expression.")
        if expr_on <= YEAR:
            self._store_expression_vals(0, "*", YEAR)
        day_of_m_spec = not self.days_of_month.contains(NO_SPEC_INT)
        day_of_w_spec = not self.days_of_week.contains(NO_SPEC_INT)
        if (not day_of_m_spec or day_of_w_spec) and (not day_of_w_spec or day_of_m_spec):
            raise ParseFailure(
                "Support for specifying both a day-of-week AND a day-of-month parameter is not implemented."
            )

    def _store_expression_vals(self, pos: int, s: str, field: int) -> int:
        incr = 0
        i = _skip_white_space(pos, s)
        if i >= len(s):
            return i
        ch = char_at(s, i)
        if "A" <= ch <= "Z" and s != "L" and s != "LW" and not is_last_day_token(s):
            sub = substring(s, i, i + 3)
            sval = -1
            eval_ = -1
            if field == MONTH:
                sval = _month_number(sub) + 1
                if sval <= 0:
                    raise ParseFailure(f"Invalid Month value: '{sub}'")
                if len(s) > i + 3:
                    ch = char_at(s, i + 3)
                    if ch == "-":
                        i += 4
                        sub = substring(s, i, i + 3)
                        eval_ = _month_number(sub) + 1
                        if eval_ <= 0:
                            raise ParseFailure(f"Invalid Month value: '{sub}'")
            elif field == DAY_OF_WEEK:
                sval = _day_of_week_number(sub)
                if sval < 0:
                    raise ParseFailure(f"Invalid Day-of-Week value: '{sub}'")
                if len(s) > i + 3:
                    ch = char_at(s, i + 3)
                    if ch == "-":
                        i += 4
                        sub = substring(s, i, i + 3)
                        eval_ = _day_of_week_number(sub)
                        if eval_ < 0:
                            raise ParseFailure(f"Invalid Day-of-Week value: '{sub}'")
                    elif ch == "#":
                        i += 4
                        self.nth_day_of_week = _parse_nth(s, i)
                    elif ch == "L":
                        self.last_day_of_week = True
                        i += 1
            else:
                raise ParseFailure(f"Illegal characters for this position: '{sub}'")
            if eval_ != -1:
                incr = 1
            self._add_to_set(sval, eval_, incr, field)
            return i + 3

        if ch == "?":
            i += 1
            if i + 1 < len(s) and s[i] != " " and s[i + 1] != "\t":
                raise ParseFailure("Illegal character after '?'")
            if field != DAY_OF_WEEK and field != DAY_OF_MONTH:
                raise ParseFailure("'?' can only be specified for Day-of-Month or Day-of-Week.")
            if field == DAY_OF_WEEK and not self.days_of_month.is_empty() and self.days_of_month.last() == NO_SPEC_INT:
                raise ParseFailure("'?' can only be specified for Day-of-Month -OR- Day-of-Week.")
            self._add_to_set(NO_SPEC_INT, -1, 0, field)
            return i

        if ch == "*" or ch == "/":
            if ch == "*" and i + 1 >= len(s):
                self._add_to_set(ALL_SPEC_INT, -1, incr, field)
                return i + 1
            if ch == "/" and (i + 1 >= len(s) or s[i + 1] == " " or s[i + 1] == "\t"):
                raise ParseFailure("'/' must be followed by an integer.")
            if ch == "*":
                i += 1
            ch = char_at(s, i)
            if ch == "/":
                i += 1
                if i >= len(s):
                    raise ParseFailure("Unexpected end of string.")
                # Quartz 的 findNextWhiteSpace 条件恒真，「*/」之后总是取到结尾
                incr = parse_int(substring(s, i, len(s)))
                i += 1
                if incr > 10:
                    i += 1
                _check_increment_range(incr, field)
            else:
                incr = 1
            self._add_to_set(ALL_SPEC_INT, -1, incr, field)
            return i

        if ch == "L":
            if field < DAY_OF_MONTH:
                raise ParseFailure("'L' not expected in seconds, minutes or hours fields.")
            i += 1
            if field == DAY_OF_WEEK:
                self._add_to_set(7, 7, 0, field)
            if field == DAY_OF_MONTH:
                dom = LAST_DAY_OFFSET_END
                nearest_weekday = False
                if len(s) > i:
                    ch = s[i]
                    if ch == "-":
                        value, following = _get_value(0, s, i + 1)
                        if value > MAX_LAST_DAY_OFFSET:
                            raise ParseFailure(f"Offset from last day must be <= {MAX_LAST_DAY_OFFSET}")
                        dom -= value
                        i = following
                    if len(s) > i:
                        ch = s[i]
                        if ch == "W":
                            nearest_weekday = True
                            i += 1
                self._expand(1)
                if nearest_weekday:
                    self.nearest_weekdays.add(dom)
                else:
                    self.days_of_month.add(dom)
            return i

        if "0" <= ch <= "9":
            val = int(ch)
            i += 1
            if i >= len(s):
                self._add_to_set(val, -1, -1, field)
            else:
                ch = s[i]
                if "0" <= ch <= "9":
                    val, i = _get_value(val, s, i)
                return self._check_next(i, s, val, field)
        else:
            raise ParseFailure("Unexpected character")
        return i

    def _check_next(self, pos: int, s: str, val: int, field: int) -> int:
        end = -1
        i = pos
        if i >= len(s):
            self._add_to_set(val, end, -1, field)
            return i
        ch = s[pos]
        if ch == "L":
            if field != DAY_OF_WEEK:
                raise ParseFailure("'L' option is not valid here.")
            if val < 1 or val > 7:
                raise ParseFailure("Day-of-Week values must be between 1 and 7")
            self.last_day_of_week = True
            self._expand(1)
            self.field_set(field).add(val)
            return i + 1
        if ch == "W":
            if field != DAY_OF_MONTH:
                raise ParseFailure("'W' option is not valid here.")
            if val > 31:
                raise ParseFailure(
                    "The 'W' option does not make sense with values larger than 31 (max number of days in a month)"
                )
            self._expand(1)
            self.nearest_weekdays.add(val)
            return i + 1
        if ch == "#":
            if field != DAY_OF_WEEK:
                raise ParseFailure("'#' option is not valid here.")
            i += 1
            self.nth_day_of_week = _parse_nth(s, i)
            self._expand(1)
            self.field_set(field).add(val)
            return i + 1
        if ch == "-":
            i += 1
            ch = char_at(s, i)
            v = parse_int(ch)
            end = v
            i += 1
            if i >= len(s):
                self._add_to_set(val, end, 1, field)
                return i
            ch = s[i]
            if "0" <= ch <= "9":
                end, i = _get_value(v, s, i)
            if i < len(s) and s[i] == "/":
                i += 1
                ch = char_at(s, i)
                v2 = parse_int(ch)
                i += 1
                if i >= len(s):
                    self._add_to_set(val, end, v2, field)
                    return i
                ch = s[i]
                if "0" <= ch <= "9":
                    v3, following = _get_value(v2, s, i)
                    self._add_to_set(val, end, v3, field)
                    return following
                self._add_to_set(val, end, v2, field)
                return i
            self._add_to_set(val, end, 1, field)
            return i
        if ch == "/":
            if i + 1 >= len(s) or s[i + 1] == " " or s[i + 1] == "\t":
                raise ParseFailure("'/' must be followed by an integer.")
            i += 1
            ch = char_at(s, i)
            v2 = parse_int(ch)
            i += 1
            if i >= len(s):
                _check_increment_range(v2, field)
                self._add_to_set(val, end, v2, field)
                return i
            ch = s[i]
            if "0" <= ch <= "9":
                v3, following = _get_value(v2, s, i)
                _check_increment_range(v3, field)
                self._add_to_set(val, end, v3, field)
                return following
            raise ParseFailure("Unexpected character after '/'")
        self._add_to_set(val, end, 0, field)
        return i + 1

    def _add_to_set(self, val: int, end: int, incr: int, field: int) -> None:
        target = self.field_set(field)
        if field in (SECOND, MINUTE):
            if (val < 0 or val > 59 or end > 59) and val != ALL_SPEC_INT:
                raise ParseFailure("Minute and Second values must be between 0 and 59")
        elif field == HOUR:
            if (val < 0 or val > 23 or end > 23) and val != ALL_SPEC_INT:
                raise ParseFailure("Hour values must be between 0 and 23")
        elif field == DAY_OF_MONTH:
            if (val < 1 or val > 31 or end > 31) and val != ALL_SPEC_INT and val != NO_SPEC_INT:
                raise ParseFailure("Day of month values must be between 1 and 31")
        elif field == MONTH:
            if (val < 1 or val > 12 or end > 12) and val != ALL_SPEC_INT:
                raise ParseFailure("Month values must be between 1 and 12")
        elif field == DAY_OF_WEEK and (val == 0 or val > 7 or end > 7) and val != ALL_SPEC_INT and val != NO_SPEC_INT:
            raise ParseFailure("Day-of-Week values must be between 1 and 7")

        if incr in (0, -1) and val != ALL_SPEC_INT:
            self._expand(1)
            if field == YEAR and val > MAX_RELEVANT_YEAR:
                target.add(YEAR_BEYOND)  # 单个年份同样记为哨兵（见 MAX_RELEVANT_YEAR）
            elif val != -1:
                target.add(val)
            else:
                target.add(NO_SPEC_INT)
            return

        start_at = val
        stop_at = end
        if val == ALL_SPEC_INT and incr <= 0:
            incr = 1
            target.add(ALL_SPEC_INT)  # 标记，同时照常填值
        if field in (SECOND, MINUTE):
            stop_at, start_at = _default_range(stop_at, start_at, 59, 0)
        elif field == HOUR:
            stop_at, start_at = _default_range(stop_at, start_at, 23, 0)
        elif field == DAY_OF_MONTH:
            stop_at, start_at = _default_range(stop_at, start_at, 31, 1)
        elif field == MONTH:
            stop_at, start_at = _default_range(stop_at, start_at, 12, 1)
        elif field == DAY_OF_WEEK:
            stop_at, start_at = _default_range(stop_at, start_at, 7, 1)
        else:
            stop_at, start_at = _default_range(stop_at, start_at, self.max_year, 1970)

        # 范围的终点小于起点时跨界：加上该字段的最大值，再取模
        max_value = -1
        if stop_at < start_at:
            if field in (SECOND, MINUTE):
                max_value = 60
            elif field == HOUR:
                max_value = 24
            elif field == MONTH:
                max_value = 12
            elif field == DAY_OF_WEEK:
                max_value = 7
            elif field == DAY_OF_MONTH:
                max_value = 31
            else:
                raise JavaRuntimeError("java.lang.IllegalArgumentException")  # Start year must be less than stop year
            stop_at += max_value
        # int 运算：步长很大时与 Java 一样溢出回绕。年份字段的取值范围不受校验（Quartz 只校验其它字段），
        # 「1970-2147483647」或大步长回绕会让 Java 展开数十亿次乃至不终止，这里按 _expand_year 有界展开。
        # 每轮按 Java 这段循环的迭代次数计入全表达式的预算（年份跳过的区间按跳过的次数计）。
        i = start_at
        while i <= stop_at:
            if field == YEAR:
                following, done, steps = self._expand_year(i, stop_at, incr)
                self._expand(steps)
                if done:
                    return
                i = following
                continue
            self._expand(1)
            if max_value == -1:
                target.add(i)
            else:
                i2 = java_mod(i, max_value)
                if i2 == 0 and field in (MONTH, DAY_OF_WEEK, DAY_OF_MONTH):
                    i2 = max_value
                target.add(i2)
            i = to_int32(i + incr)

    def _expand_year(self, i: int, stop_at: int, incr: int) -> tuple[int, bool, int]:
        """年份字段展开循环的一段，与 Java 的 `for (i = startAt; i <= stopAt; i += incr)` 结果等价。

        1..2999 的取值照常加入；大于 2999 的一段记为哨兵，直接跳到这一段最后一个不大于 stop_at 的值再加步长
        （回绕或结束）；不大于 0 的一段整段跳过（不会溢出）。返回下一轮的 i、done 表示循环结束、
        以及这一段相当于 Java 的迭代次数。
        """
        if i <= 0:
            # 跳到第一个不小于 1 的值：i + k*incr <= incr，不会溢出
            k = (1 - i + incr - 1) // incr
            return i + k * incr, False, k
        if i > MAX_RELEVANT_YEAR:
            self.years.add(YEAR_BEYOND)
            k = (stop_at - i) // incr
            after = i + (k + 1) * incr
            if after > 2147483647:
                return to_int32(after), False, k + 1  # int 溢出回绕为负数，Java 继续循环
            return 0, True, k + 1
        self.years.add(i)
        return to_int32(i + incr), False, 1  # i <= 2999、incr <= 2147483647：与 Java 一样回绕
