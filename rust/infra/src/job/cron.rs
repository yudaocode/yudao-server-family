//! Quartz 风格的 CRON 表达式，对应 Java `CronUtils`（`org.quartz.CronExpression`）。
//!
//! 秒必填，共 6 或 7 段（第 7 段为年）；星期 1-7 表示周日到周六；日与星期必须恰有一个为 `?`。
//! 按服务端时区（[`yudao_framework::common::util::time::time_zone`]）计算。解析交给 `croner` 的 Quartz 兼容模式，
//! 个别边角语法（如 `LW`、`15W` 与 Quartz 的取值上限）以 `croner` 为准。

use chrono::{NaiveDateTime, TimeZone};
use croner::Cron;
use croner::parser::{CronParser, Seconds, Year};

/// 解析表达式；不合法时返回 `None`。
pub(crate) fn parse(expression: &str) -> Option<Cron> {
    let expression = expression.trim();
    let fields: Vec<&str> = expression.split_whitespace().collect();
    if !(6..=7).contains(&fields.len()) {
        return None;
    }
    // Quartz：日（第 4 段）与星期（第 6 段）必须恰有一个为 `?`，其它段不允许 `?`
    let dom_any = fields[3] == "?";
    let dow_any = fields[5] == "?";
    if dom_any == dow_any {
        return None;
    }
    if fields
        .iter()
        .enumerate()
        .any(|(index, field)| index != 3 && index != 5 && field.contains('?'))
    {
        return None;
    }
    CronParser::builder()
        .seconds(Seconds::Required)
        .year(Year::Optional)
        .alternative_weekdays(true)
        .sloppy_ranges(true)
        .build()
        .parse(&expression.to_ascii_uppercase())
        .ok()
}

/// 对应 Java `CronUtils#isValid`。
pub(crate) fn is_valid(expression: &str) -> bool {
    parse(expression).is_some()
}

/// 严格晚于 `after`（服务端时区的本地时间）的下一次触发时间。
pub(crate) fn next_after(cron: &Cron, after: NaiveDateTime) -> Option<NaiveDateTime> {
    let zone = yudao_framework::common::util::time::time_zone();
    let start = zone
        .from_local_datetime(&after)
        .earliest()
        .unwrap_or_else(|| zone.from_utc_datetime(&after));
    cron.find_next_occurrence(&start, false)
        .ok()
        .map(|time| time.naive_local())
}

/// 对应 Java `CronUtils#getNextTimes`：从当前时间起的 `n` 个触发时间，没有更多时提前结束。
/// 表达式不合法时 Java 抛 `IllegalArgumentException`（系统异常），这里返回 `None`。
pub(crate) fn next_times(expression: &str, n: i32) -> Option<Vec<NaiveDateTime>> {
    let cron = parse(expression)?;
    let mut times = Vec::new();
    let mut cursor = yudao_framework::common::util::time::now();
    for _ in 0..n.max(0) {
        let Some(next) = next_after(&cron, cursor) else {
            break;
        };
        times.push(next);
        cursor = next;
    }
    Some(times)
}

#[cfg(test)]
mod tests {
    use chrono::NaiveDate;

    use super::*;

    #[test]
    fn quartz_rules() {
        assert!(is_valid("0 0 3 * * ?"));
        assert!(is_valid("0/5 * * * * ?"));
        assert!(is_valid("0 0 12 ? * 2-6"));
        assert!(is_valid("0 0 12 ? * MON 2099"));
        assert!(!is_valid("0 0 3 * * *"), "日与星期都不是 ?");
        assert!(!is_valid("0 0 3 ? * ?"), "日与星期都是 ?");
        assert!(!is_valid("* * * * ?"), "只有 5 段");
        assert!(!is_valid("0 0 25 * * ?"));
        assert!(!is_valid("abc"));
    }

    #[test]
    fn next_fire_times() {
        let cron = parse("0 30 2 * * ?").unwrap();
        let base = NaiveDate::from_ymd_opt(2026, 1, 1)
            .unwrap()
            .and_hms_opt(2, 30, 0)
            .unwrap();
        let next = next_after(&cron, base).unwrap();
        assert_eq!(
            next,
            NaiveDate::from_ymd_opt(2026, 1, 2)
                .unwrap()
                .and_hms_opt(2, 30, 0)
                .unwrap()
        );
        // Quartz 星期：1 = 周日
        let sunday = parse("0 0 0 ? * 1").unwrap();
        let next = next_after(&sunday, base).unwrap();
        assert_eq!(next.date(), NaiveDate::from_ymd_opt(2026, 1, 4).unwrap());
        assert_eq!(next_times("0/10 * * * * ?", 3).unwrap().len(), 3);
    }
}
