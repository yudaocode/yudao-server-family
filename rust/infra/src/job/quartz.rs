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
// 改写声明：yudao-server-family 项目于 2026 年由 Java 改写为 Rust，改动与归属见同目录 NOTICE。

//! Quartz 2.5.2 `org.quartz.CronExpression` 的解析与下一次触发时间，包括它的怪癖：名称之后的多余字符被忽略、
//! 范围可以跨界（`22-6`）、99 与 98 当作 `*` 与 `?`。

use std::collections::BTreeSet;
use std::sync::LazyLock;

use chrono::{
    DateTime, Datelike, LocalResult, NaiveDate, NaiveDateTime, NaiveTime, Offset, SubsecRound,
    TimeDelta, TimeZone, Timelike, Utc,
};
use chrono_tz::Tz;
use yudao_framework::common::util::str::parse_java_int;

/// `*` 与 `?` 在取值集合里的标记。
const ALL: i32 = 99;
const NO_SPEC: i32 = 98;

/// 日字段的 `L` 存为 `LAST_DAY_END`，`L-n` 存为它减 n，最多减到 `LAST_DAY_START`。
const LAST_DAY_START: i32 = 32;
const LAST_DAY_END: i32 = LAST_DAY_START + MAX_LAST_DAY_OFFSET;
const MAX_LAST_DAY_OFFSET: i32 = 30;

/// 计算到这一年之后就不再触发；更大的年份取值结果相同，统一存成后一年。
const LAST_YEAR: i32 = 2999;
const AFTER_LAST_YEAR: NaiveDateTime = NaiveDate::from_ymd_opt(LAST_YEAR + 1, 1, 1)
    .unwrap()
    .and_time(NaiveTime::MIN);

/// 表达式的字节数与展开的取值个数上限。Quartz 不设限，`1970-2147483647` 这样的年份会耗尽内存。
const MAX_LENGTH: usize = 64 << 10;
const MAX_VALUES: u32 = 1 << 20;

/// `CronExpression.MAX_YEAR`：类加载时的年份加 100。
static MAX_YEAR: LazyLock<i32> =
    LazyLock::new(|| yudao_framework::common::util::time::now().year() + 100);

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Field {
    Second,
    Minute,
    Hour,
    DayOfMonth,
    Month,
    DayOfWeek,
    Year,
}

const FIELDS: [Field; 7] = [
    Field::Second,
    Field::Minute,
    Field::Hour,
    Field::DayOfMonth,
    Field::Month,
    Field::DayOfWeek,
    Field::Year,
];

/// 解析后的表达式。
#[derive(Debug, Clone)]
pub(crate) struct Cron {
    /// 各字段的取值，按 [`Field`] 排列。
    values: [BTreeSet<i32>; 7],
    nearest_weekdays: BTreeSet<i32>,
    last_day_of_week: bool,
    nth_day_of_week: Option<i32>,
    max_year: i32,
    expanded: u32,
}

// ========== 解析 ==========

impl Cron {
    /// 不合法时返回 `None`。
    pub(super) fn parse(expression: &str) -> Option<Self> {
        Self::parse_until(expression, *MAX_YEAR)
    }

    fn parse_until(expression: &str, max_year: i32) -> Option<Self> {
        if expression.len() > MAX_LENGTH {
            return None;
        }
        // Java 按 UTF-16 下标取字符；代理项不是任何合法字符，用替换字符占位
        let text: Vec<char> = expression
            .to_uppercase()
            .encode_utf16()
            .map(|unit| char::from_u32(unit.into()).unwrap_or(char::REPLACEMENT_CHARACTER))
            .collect();
        let tokens: Vec<&[char]> = text
            .split(|c| matches!(c, ' ' | '\t'))
            .filter(|token| !token.is_empty())
            .collect();
        if !(6..=7).contains(&tokens.len()) {
            return None;
        }
        let mut cron = Self {
            values: Default::default(),
            nearest_weekdays: BTreeSet::new(),
            last_day_of_week: false,
            nth_day_of_week: None,
            max_year,
            expanded: 0,
        };
        for (field, token) in FIELDS.into_iter().zip(&tokens) {
            let token = trim(token);
            if field == Field::DayOfWeek
                && (token.contains(&'L') && token.contains(&',')
                    || token.iter().filter(|c| **c == '#').count() > 1)
            {
                return None;
            }
            for item in token.split(|c| *c == ',').filter(|item| !item.is_empty()) {
                cron.store(item, field)?;
            }
        }
        if tokens.len() == 6 {
            cron.store(&['*'], Field::Year)?;
        }
        // 日与星期恰有一个为 `?`
        let day_of_month = cron.values(Field::DayOfMonth).contains(&NO_SPEC);
        let day_of_week = cron.values(Field::DayOfWeek).contains(&NO_SPEC);
        (day_of_month != day_of_week).then_some(cron)
    }

    fn values(&self, field: Field) -> &BTreeSet<i32> {
        &self.values[field as usize]
    }

    /// `storeExpressionVals`：解析一个字段里逗号隔开的一项。
    fn store(&mut self, item: &[char], field: Field) -> Option<()> {
        match item[0] {
            'A'..='Z' if !is_last_day(item) => self.store_name(item, field),
            '?' => {
                let allowed = match field {
                    Field::DayOfMonth => true,
                    Field::DayOfWeek => self.values(Field::DayOfMonth).last() != Some(&NO_SPEC),
                    _ => false,
                };
                if !allowed || item.len() > 2 {
                    return None;
                }
                self.add(NO_SPEC, -1, 0, field)
            }
            '*' if item.len() == 1 => self.add(ALL, -1, 0, field),
            first @ ('*' | '/') => {
                let rest = if first == '*' { &item[1..] } else { item };
                // `*` 之后不是 `/` 的字符被忽略
                let step = if rest[0] == '/' {
                    let step = parse_int(&rest[1..])?;
                    check_step(step, field)?;
                    step
                } else {
                    1
                };
                self.add(ALL, -1, step, field)
            }
            'L' => self.store_last(item, field),
            digit @ '0'..='9' => {
                let value = digit as i32 - '0' as i32;
                match item.get(1) {
                    None => self.add(value, -1, 0, field),
                    Some('0'..='9') => {
                        let (value, at) = number(value, item, 1)?;
                        self.store_number(value, item, at, field)
                    }
                    Some(_) => self.store_number(value, item, 1, field),
                }
            }
            _ => None,
        }
    }

    /// 以月份或星期名称开头的一项。名称后的步长等其它字符被忽略。
    fn store_name(&mut self, item: &[char], field: Field) -> Option<()> {
        let index = match field {
            Field::Month => month_number,
            Field::DayOfWeek => day_of_week_number,
            _ => return None,
        };
        let start = index(item.get(..3)?)?;
        match item.get(3) {
            Some('-') => {
                let end = index(item.get(4..7)?)?;
                return self.add(start, end, 1, field);
            }
            Some('#') if field == Field::DayOfWeek => {
                self.nth_day_of_week = Some(parse_nth(&item[4..])?);
            }
            Some('L') if field == Field::DayOfWeek => self.last_day_of_week = true,
            _ => {}
        }
        self.add(start, -1, 0, field)
    }

    /// `L`、`LW`、`L-3`、`L-3W`。月份、年份字段里的 `L` 不报错，但也不取任何值。
    fn store_last(&mut self, item: &[char], field: Field) -> Option<()> {
        match field {
            Field::Second | Field::Minute | Field::Hour => None,
            Field::DayOfWeek => self.add(7, 7, 0, field),
            Field::Month | Field::Year => Some(()),
            Field::DayOfMonth => {
                let (mut day, mut at) = (LAST_DAY_END, 1);
                if item.get(at) == Some(&'-') {
                    let (offset, next) = number(0, item, 2)?;
                    if offset > MAX_LAST_DAY_OFFSET {
                        return None;
                    }
                    day -= offset;
                    at = next;
                }
                self.count()?;
                if item.get(at) == Some(&'W') {
                    self.nearest_weekdays.insert(day);
                } else {
                    self.values[field as usize].insert(day);
                }
                Some(())
            }
        }
    }

    /// `checkNext`：数字之后的部分，`at` 是数字后一位。
    fn store_number(&mut self, value: i32, item: &[char], at: usize, field: Field) -> Option<()> {
        match item.get(at) {
            Some('L') => {
                if field != Field::DayOfWeek || !(1..=7).contains(&value) {
                    return None;
                }
                self.last_day_of_week = true;
                self.count()?;
                self.values[field as usize].insert(value);
                Some(())
            }
            Some('W') => {
                if field != Field::DayOfMonth || value > 31 {
                    return None;
                }
                self.count()?;
                self.nearest_weekdays.insert(value);
                Some(())
            }
            Some('#') => {
                if field != Field::DayOfWeek {
                    return None;
                }
                self.nth_day_of_week = Some(parse_nth(&item[at + 1..])?);
                self.count()?;
                self.values[field as usize].insert(value);
                Some(())
            }
            Some('-') => {
                let (end, at) = digits(item, at + 1)?;
                // 带终点的步长不检查上限
                let step = match item.get(at) {
                    Some('/') => digits(item, at + 1)?.0,
                    _ => 1,
                };
                self.add(value, end, step, field)
            }
            Some('/') => {
                let (step, next) = digits(item, at + 1)?;
                // 步长只有一位且后面还有别的字符时不合法
                if next == at + 2 && next < item.len() {
                    return None;
                }
                check_step(step, field)?;
                self.add(value, -1, step, field)
            }
            _ => self.add(value, -1, 0, field),
        }
    }

    /// `addToSet`：`end` 为 -1 表示没有终点，`step` 为 0 表示单个取值。
    fn add(&mut self, value: i32, end: i32, step: i32, field: Field) -> Option<()> {
        let (min, max) = match field {
            Field::Second | Field::Minute => (0, 59),
            Field::Hour => (0, 23),
            Field::DayOfMonth => (1, 31),
            Field::Month => (1, 12),
            Field::DayOfWeek => (1, 7),
            Field::Year => (1970, self.max_year),
        };
        let marker = value == ALL
            || value == NO_SPEC && matches!(field, Field::DayOfMonth | Field::DayOfWeek);
        // 年份不校验
        if field != Field::Year && !marker && (value < min || value > max || end > max) {
            return None;
        }
        if step == 0 && value != ALL {
            self.count()?;
            self.insert(value, field);
            return Some(());
        }

        let mut step = step;
        if value == ALL && step <= 0 {
            step = 1;
            self.insert(ALL, field);
        }
        let start = if value == ALL { min } else { value };
        let mut stop = if end == -1 { max } else { end };
        // 终点小于起点时跨界：加一圈再取模
        let mut cycle = None;
        if stop < start {
            if field == Field::Year {
                return None;
            }
            let size = max - min + 1;
            stop += size;
            cycle = Some(size);
        }
        let mut current = start;
        while current <= stop {
            self.count()?;
            let value = match cycle {
                Some(size) if current % size == 0 && min == 1 => size,
                Some(size) => current % size,
                None => current,
            };
            self.insert(value, field);
            // 年份步长很大时与 Java `int` 一样回绕
            current = current.wrapping_add(step);
        }
        Some(())
    }

    fn insert(&mut self, value: i32, field: Field) {
        let value = if field == Field::Year {
            value.min(LAST_YEAR + 1)
        } else {
            value
        };
        self.values[field as usize].insert(value);
    }

    fn count(&mut self) -> Option<()> {
        self.expanded += 1;
        (self.expanded <= MAX_VALUES).then_some(())
    }
}

/// Java `String#trim`。
fn trim(text: &[char]) -> &[char] {
    let blank = |c: &char| *c <= ' ';
    let start = text.iter().position(|c| !blank(c)).unwrap_or(text.len());
    let end = text
        .iter()
        .rposition(|c| !blank(c))
        .map_or(start, |at| at + 1);
    &text[start..end]
}

/// `L`、`LW` 或匹配 `L-[0-9]*W?`。
fn is_last_day(item: &[char]) -> bool {
    match item {
        ['L'] | ['L', 'W'] => true,
        ['L', '-', rest @ ..] => {
            let rest = rest.strip_suffix(&['W']).unwrap_or(rest);
            rest.iter().all(char::is_ascii_digit)
        }
        _ => false,
    }
}

fn month_number(name: &[char]) -> Option<i32> {
    const NAMES: [&str; 12] = [
        "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
    ];
    name_index(name, &NAMES)
}

fn day_of_week_number(name: &[char]) -> Option<i32> {
    name_index(name, &["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"])
}

/// 名称的序号，从 1 开始。
fn name_index(name: &[char], names: &[&str]) -> Option<i32> {
    let index = names
        .iter()
        .position(|candidate| candidate.chars().eq(name.iter().copied()))?;
    i32::try_from(index + 1).ok()
}

/// Java `Integer.parseInt`，可带符号，认全角等 Unicode 数字。
fn parse_int(text: &[char]) -> Option<i32> {
    parse_java_int(&text.iter().collect::<String>())
}

fn parse_nth(text: &[char]) -> Option<i32> {
    parse_int(text).filter(|nth| (1..=5).contains(nth))
}

/// `getValue`：把 `at` 起连续的 ASCII 数字接在 `value` 之后；返回数值与数字后一位。
fn number(value: i32, item: &[char], at: usize) -> Option<(i32, usize)> {
    item.get(at)?;
    let length = item[at..].iter().take_while(|c| c.is_ascii_digit()).count();
    let text: String = value
        .to_string()
        .chars()
        .chain(item[at..at + length].iter().copied())
        .collect();
    Some((parse_java_int(&text)?, at + length))
}

/// `at` 处必须是一位数字（可以是全角等 Unicode 数字），再接上后面的 ASCII 数字。
fn digits(item: &[char], at: usize) -> Option<(i32, usize)> {
    let value = parse_int(item.get(at..=at)?)?;
    match item.get(at + 1) {
        Some('0'..='9') => number(value, item, at + 1),
        _ => Some((value, at + 1)),
    }
}

/// `checkIncrementRange`。
fn check_step(step: i32, field: Field) -> Option<()> {
    let max = match field {
        Field::Second | Field::Minute => 59,
        Field::Hour => 23,
        Field::DayOfMonth => 31,
        Field::Month => 12,
        Field::DayOfWeek => 7,
        Field::Year => i32::MAX,
    };
    (step <= max).then_some(())
}

// ========== 下一次触发 ==========

/// 墙上时间。各项允许超出范围，换算时进位。
#[derive(Debug, Clone, Copy)]
struct Wall {
    year: i32,
    month: i32,
    day: i32,
    hour: i32,
    minute: i32,
    second: i32,
}

impl Wall {
    fn midnight(year: i32, month: i32, day: i32) -> Self {
        Self {
            year,
            month,
            day,
            hour: 0,
            minute: 0,
            second: 0,
        }
    }

    fn of(time: &DateTime<Tz>) -> Self {
        let local = time.naive_local();
        Self {
            year: local.year(),
            month: local.month() as i32,
            day: local.day() as i32,
            hour: local.hour() as i32,
            minute: local.minute() as i32,
            second: local.second() as i32,
        }
    }

    /// 同 `GregorianCalendar` 的宽松换算：夏令时跳过的时刻按切换前的偏移解释，重复的时刻取后一次。
    ///
    /// 步长接近 `int` 上限时回绕出的取值会把时间推到很久以前。Java 的 `YEAR` 在公元前是正数，超过 `LAST_YEAR`
    /// 同样不再触发，这里统一换成 `LAST_YEAR` 的后一年。
    fn resolve(self, zone: Tz) -> DateTime<Tz> {
        let months = i64::from(self.year) * 12 + i64::from(self.month) - 1;
        let days = TimeDelta::days(i64::from(self.day) - 1);
        let minutes = i64::from(self.hour) * 60 + i64::from(self.minute);
        let seconds = TimeDelta::seconds(minutes * 60 + i64::from(self.second));
        let local = i32::try_from(months.div_euclid(12))
            .ok()
            .and_then(|year| NaiveDate::from_ymd_opt(year, months.rem_euclid(12) as u32 + 1, 1))
            .and_then(|first| first.and_time(NaiveTime::MIN).checked_add_signed(days))
            .and_then(|date| date.checked_add_signed(seconds))
            .filter(|local| local.year() > -LAST_YEAR)
            .unwrap_or(AFTER_LAST_YEAR);
        match zone.from_local_datetime(&local) {
            LocalResult::Single(time) => time,
            LocalResult::Ambiguous(_, later) => later,
            LocalResult::None => {
                let before = zone.offset_from_utc_datetime(&(local - TimeDelta::days(1)));
                let offset = TimeDelta::seconds(before.fix().local_minus_utc().into());
                zone.from_utc_datetime(&(local - offset))
            }
        }
    }
}

/// 当前推算到的时刻：改动墙上时间后重新换算并归一。
struct Calendar {
    zone: Tz,
    wall: Wall,
}

impl Calendar {
    fn set(&mut self, change: impl FnOnce(&mut Wall)) -> Wall {
        change(&mut self.wall);
        self.wall = Wall::of(&self.wall.resolve(self.zone));
        self.wall
    }

    /// `setCalendarHour`：设置小时；夏令时跳过该小时时改设下一小时。
    fn set_hour(&mut self, hour: i32, change: impl FnOnce(&mut Wall)) {
        let wall = self.set(|wall| {
            change(wall);
            wall.hour = hour;
        });
        if wall.hour != hour && hour != 24 {
            self.set(|wall| wall.hour = hour + 1);
        }
    }
}

/// 不小于 `value` 的最小取值。
fn ceiling(values: &BTreeSet<i32>, value: i32) -> Option<i32> {
    values.range(value..).next().copied()
}

fn last_day_of_month(year: i32, month: i32) -> i32 {
    match month {
        2 if year % 4 == 0 && year % 100 != 0 || year % 400 == 0 => 29,
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

/// 从星期 `today` 到下一个（含当天）星期 `target` 的天数。
fn days_until(today: i32, target: i32) -> i32 {
    if today > target {
        target + 7 - today
    } else {
        target - today
    }
}

/// 日字段算出的结果。
enum Day {
    /// 停在这一天，时分秒不变。
    At(i32),
    /// 跳到某月某日的零点重新推算。
    Jump { month: i32, day: i32 },
}

impl Cron {
    /// `getTimeAfter`：严格晚于 `after` 所在这一秒的下一次触发。`Some(None)` 表示不再触发，`None` 表示 Java 抛异常
    /// （字段没有任何取值）或不结束。
    pub(super) fn next_after(
        &self,
        after: DateTime<Utc>,
        zone: Tz,
    ) -> Option<Option<DateTime<Utc>>> {
        let after = after.trunc_subsecs(0) + TimeDelta::seconds(1);
        let mut calendar = Calendar {
            zone,
            wall: Wall::of(&after.with_timezone(&zone)),
        };
        loop {
            let now = calendar.wall;
            if now.year > LAST_YEAR {
                return Some(None);
            }

            let seconds = self.values(Field::Second);
            let now = match ceiling(seconds, now.second) {
                Some(second) => calendar.set(|wall| wall.second = second),
                None => {
                    let second = *seconds.first()?;
                    calendar.set(|wall| {
                        wall.second = second;
                        wall.minute += 1;
                    })
                }
            };

            let minutes = self.values(Field::Minute);
            let (minute, hour) = match ceiling(minutes, now.minute) {
                Some(minute) => (minute, now.hour),
                None => (*minutes.first()?, now.hour + 1),
            };
            if minute != now.minute {
                calendar.set_hour(hour, |wall| {
                    wall.second = 0;
                    wall.minute = minute;
                });
                continue;
            }

            let hours = self.values(Field::Hour);
            let (hour, day) = match ceiling(hours, now.hour) {
                Some(hour) => (hour, now.day),
                None => (*hours.first()?, now.day + 1),
            };
            if hour != now.hour {
                calendar.set_hour(hour, |wall| {
                    wall.second = 0;
                    wall.minute = 0;
                    wall.day = day;
                });
                continue;
            }

            let day = if self.values(Field::DayOfWeek).contains(&NO_SPEC) {
                self.day_of_month(now, after, zone)
            } else {
                self.day_of_week(now)?
            };
            let now = match day {
                Day::At(day) => calendar.set(|wall| wall.day = day),
                Day::Jump { month, day } => {
                    calendar.set(|wall| *wall = Wall::midnight(now.year, month, day));
                    continue;
                }
            };

            if now.year > self.max_year {
                return Some(None);
            }
            let months = self.values(Field::Month);
            let (month, year) = match ceiling(months, now.month) {
                Some(month) => (month, now.year),
                None => (*months.first()?, now.year + 1),
            };
            if month != now.month {
                calendar.set(|wall| *wall = Wall::midnight(year, month, 1));
                continue;
            }

            let Some(year) = ceiling(self.values(Field::Year), now.year) else {
                return Some(None);
            };
            if year != now.year {
                calendar.set(|wall| *wall = Wall::midnight(year, 1, 1));
                continue;
            }
            return Some(Some(now.resolve(zone).with_timezone(&Utc)));
        }
    }

    /// 按每月第几天。
    fn day_of_month(&self, now: Wall, after: DateTime<Utc>, zone: Tz) -> Day {
        let last = last_day_of_month(now.year, now.month);
        let plain = smallest_day(self.values(Field::DayOfMonth), now.day, last);
        // 最近的工作日：周六提前、周日推后，但不跨月；移动后已经过去的不算
        let weekday = smallest_day(&self.nearest_weekdays, now.day, last)
            .map(|day| {
                let date = Wall::midnight(now.year, now.month, day).resolve(zone);
                match date.weekday().number_from_sunday() {
                    7 if day == 1 => day + 2,
                    7 => day - 1,
                    1 if day == last => day - 2,
                    1 => day + 1,
                    _ => day,
                }
            })
            .filter(|day| Wall { day: *day, ..now }.resolve(zone) >= after);
        let (month, day) = match (plain, weekday) {
            (Some(plain), Some(weekday)) if plain >= weekday => return Day::At(weekday),
            (None, Some(weekday)) => return Day::At(weekday),
            (Some(plain), _) => (now.month, plain),
            (None, None) => (now.month + 1, 1),
        };
        if (month, day) == (now.month, now.day) {
            Day::At(day)
        } else {
            Day::Jump { month, day }
        }
    }

    /// 按星期几；星期字段没有取值时返回 `None`。
    fn day_of_week(&self, now: Wall) -> Option<Day> {
        let values = self.values(Field::DayOfWeek);
        let last = last_day_of_month(now.year, now.month);
        let date = NaiveDate::from_ymd_opt(now.year, now.month as u32, now.day as u32)?;
        let today = date.weekday().number_from_sunday() as i32;
        let first = *values.first()?;
        let next_month = Day::Jump {
            month: now.month + 1,
            day: 1,
        };
        let mut day = now.day;
        if self.last_day_of_week {
            day += days_until(today, first);
            if day > last {
                return Some(next_month);
            }
            day += (last - day) / 7 * 7;
        } else if let Some(nth) = self.nth_day_of_week {
            // 步长回绕出负数时，Java 会一直跳回同一天
            if first < 0 {
                return None;
            }
            day += days_until(today, first);
            let weeks = nth - (day + 6) / 7;
            day += weeks * 7;
            if weeks < 0 || day > last {
                return Some(next_month);
            }
        } else {
            // 步长回绕出负数时，Java 停在当天
            day += days_until(today, ceiling(values, today).unwrap_or(first)).max(0);
            if day > last {
                return Some(next_month);
            }
        }
        Some(if day == now.day {
            Day::At(day)
        } else {
            Day::Jump {
                month: now.month,
                day,
            }
        })
    }
}

/// `findSmallestDay`：本月 `day` 及之后最近的一天，`last` 是本月最后一天。
fn smallest_day(days: &BTreeSet<i32>, day: i32, last: i32) -> Option<i32> {
    let from_end = ceiling(days, LAST_DAY_END - (last - day));
    match ceiling(days, day) {
        // 与「L」「L-n」比较时，Quartz 一律按 31 天的月份换算
        Some(plain)
            if plain <= last && from_end.is_none_or(|end| plain < end - LAST_DAY_START + 1) =>
        {
            Some(plain)
        }
        _ => from_end.map(|end| last - (LAST_DAY_END - end)),
    }
}

#[cfg(test)]
mod tests {
    use std::io::Read;

    use super::*;

    /// Quartz 2.5.2 实跑样本（JDK 17，2026 年加载）：表达式是否合法，以及从起点起连续 5 次触发。每行是编号、时区、
    /// 起点毫秒、十六进制的表达式、结果。
    #[test]
    fn matches_quartz_samples() {
        let mut samples = String::new();
        flate2::read::GzDecoder::new(&include_bytes!("testdata/quartz_probe.tsv.gz")[..])
            .read_to_string(&mut samples)
            .unwrap();
        let years = include_str!("testdata/year_bound_probe.tsv");
        assert_eq!(
            (samples.lines().count(), years.lines().count()),
            (9740, 210)
        );

        // chrono-tz 的夏令时只推算到 2099 年，之后按标准时间；JDK 按现行规则一直推算
        let after_2099 = 4_102_444_800_000;
        let (mut skipped, mut no_summer_time, mut failed) = (0, 0, Vec::new());
        for line in samples.lines().chain(years.lines()) {
            let fields: Vec<&str> = line.splitn(5, '\t').collect();
            let [_, zone, start, expression, expected] = fields[..] else {
                panic!("{line}");
            };
            let zone: Tz = zone.parse().unwrap();
            // 摩洛哥的夏令时每年公布，时区库与 JDK 不同时跳过
            if zone == Tz::Africa__Casablanca && offset_at(zone, 1_793_487_659_000) != 3600 {
                skipped += 1;
                continue;
            }
            let bytes = hex::decode(expression).unwrap();
            let expression = String::from_utf8_lossy(&bytes);
            let actual = fires(&expression, start.parse().unwrap(), zone);
            let hour_late = || {
                let expected = expected.split('\t').map(|time| time.parse::<i64>());
                let actual = actual.split('\t').map(|time| time.parse::<i64>());
                expected.zip(actual).all(|pair| {
                    matches!(pair, (Ok(java), Ok(rust)) if java > after_2099 && rust - java == 3_600_000)
                })
            };
            if actual != expected && hour_late() {
                no_summer_time += 1;
            } else if actual != expected {
                failed.push(format!("{expression:?} {line}\n  实际 {actual}"));
            }
        }
        assert!(skipped <= 200, "跳过 {skipped} 条");
        assert_eq!(no_summer_time, 6);
        assert!(
            failed.is_empty(),
            "{} 条不一致：\n{}",
            failed.len(),
            failed[..failed.len().min(20)].join("\n")
        );
    }

    fn offset_at(zone: Tz, millis: i64) -> i32 {
        let time = DateTime::from_timestamp_millis(millis).unwrap();
        zone.offset_from_utc_datetime(&time.naive_utc())
            .fix()
            .local_minus_utc()
    }

    fn fires(expression: &str, start: i64, zone: Tz) -> String {
        let Some(cron) = Cron::parse_until(expression, 2126) else {
            return "INVALID".to_owned();
        };
        let mut result = Vec::new();
        let mut at = DateTime::from_timestamp_millis(start).unwrap();
        for _ in 0..5 {
            match cron.next_after(at, zone) {
                None => {
                    result.push("EXC".to_owned());
                    break;
                }
                Some(None) => {
                    result.push("END".to_owned());
                    break;
                }
                Some(Some(next)) => {
                    result.push(next.timestamp_millis().to_string());
                    at = next;
                }
            }
        }
        result.join("\t")
    }

    /// Java 在这些表达式上耗尽内存或不结束，没有可对照的结果。
    #[test]
    fn oversized_expressions_are_rejected() {
        for years in [
            "1970-2147483647",
            "3001-2147483646",
            "0-2147483647/2",
            "2147483000-2147483647/1000",
        ] {
            assert!(
                Cron::parse(&format!("0 0 0 1 1 ? {years}")).is_none(),
                "{years}"
            );
        }
        let base = "0 0 0 * * ?";
        let padded = base.to_owned() + &" ".repeat(MAX_LENGTH - base.len());
        assert!(Cron::parse(&padded).is_some());
        assert!(Cron::parse(&format!("{padded} ")).is_none());
    }
}
