//! CRON 表达式，对应 Java `CronUtils`；解析与推算见 [`super::quartz`]，按服务端时区
//! （[`yudao_framework::common::util::time::time_zone`]）计算。

use chrono::{DateTime, NaiveDateTime, TimeDelta, Utc};
use yudao_framework::common::util::time::time_zone;

pub(super) use super::quartz::Cron;

/// 晚于计划时刻这么多秒以上的触发视为错过（`org.quartz.jobStore.misfireThreshold`）。
pub(super) const MISFIRE_SECONDS: i64 = 60;

/// 计划在 `planned`、到 `now` 才能执行的一次，按什么时刻触发。错过的按默认策略（`withMisfireHandlingInstruction`
/// 未设置时为 `FIRE_ONCE_NOW`）视为现在触发，其间的各次随之合并；没有错过的仍是计划时刻，后面的逐个补。
pub(super) fn fire_time(planned: DateTime<Utc>, now: DateTime<Utc>) -> DateTime<Utc> {
    if (now - planned).num_seconds() >= MISFIRE_SECONDS {
        now
    } else {
        planned
    }
}

/// 解析表达式；不合法时返回 `None`。
pub(crate) fn parse(expression: &str) -> Option<Cron> {
    Cron::parse(expression)
}

/// 严格晚于 `after` 的下一次触发时刻，精确到秒。
pub(super) fn next_utc(cron: &Cron, after: DateTime<Utc>) -> Option<DateTime<Utc>> {
    cron.next_after(after, time_zone()).flatten()
}

/// 新触发器的第一次触发时刻：当前这一秒符合的立即触发（`CronTriggerImpl#computeFirstFireTime` 从开始时间减一秒
/// 往后找）。
pub(super) fn first_utc(cron: &Cron, now: DateTime<Utc>) -> Option<DateTime<Utc>> {
    next_utc(cron, now - TimeDelta::seconds(1))
}

/// 对应 Java `CronUtils#getNextTimes`：从当前时间起的 `n` 个触发时间，没有更多时提前结束。
/// 表达式不合法、字段没有取值时 Java 抛异常（系统异常），这里返回 `None`。
pub(crate) fn next_times(expression: &str, n: i32) -> Option<Vec<NaiveDateTime>> {
    let cron = parse(expression)?;
    let mut times = Vec::new();
    let mut cursor = Utc::now();
    for _ in 0..n.max(0) {
        let Some(next) = cron.next_after(cursor, time_zone())? else {
            break;
        };
        times.push(next.with_timezone(&time_zone()).naive_local());
        cursor = next;
    }
    Some(times)
}

#[cfg(test)]
mod tests {
    use chrono::TimeZone;

    use super::*;

    #[test]
    fn quartz_rules() {
        assert!(parse("0 0 3 * * ?").is_some());
        assert!(parse("0/5 * * * * ?").is_some());
        assert!(parse("0 0 12 ? * 2-6").is_some());
        assert!(parse("0 0 12 ? * MON 2099").is_some());
        assert!(parse("0 0 3 * * *").is_none(), "日与星期都不是 ?");
        assert!(parse("0 0 3 ? * ?").is_none(), "日与星期都是 ?");
        assert!(parse("* * * * ?").is_none(), "只有 5 段");
        assert!(parse("0 0 25 * * ?").is_none());
        assert!(parse("abc").is_none());
        // 夜间时段等跨界范围、月末前几天、每周六
        for expression in ["0 0/10 22-6 * * ?", "0 0 0 L-2 * ?", "0 0 1 ? * L"] {
            assert!(parse(expression).is_some(), "{expression}");
        }
        // 只有逗号的字段能解析，推算时 Java 抛异常
        assert!(next_times(", 0 0 * * ?", 1).is_none());
    }

    #[test]
    fn missed_fires_merge_from_threshold() {
        let planned = Utc.with_ymd_and_hms(2026, 1, 1, 0, 0, 0).unwrap();
        let after = |millis| planned + TimeDelta::milliseconds(millis);
        assert_eq!(fire_time(planned, after(-3)), planned);
        assert_eq!(fire_time(planned, after(59_999)), planned);
        assert_eq!(fire_time(planned, after(60_000)), after(60_000));

        // 每 10 秒一次：没有错过的接着补下一次，错过的从现在往后算
        let cron = parse("0/10 * * * * ?").unwrap();
        let next = |now| next_utc(&cron, fire_time(planned, now)).unwrap();
        assert_eq!(next(after(35_000)), after(10_000));
        assert_eq!(next(after(65_300)), after(70_000));
        assert_eq!(next(after(70_300)), after(80_000));

        let first = |millis| first_utc(&cron, after(millis)).unwrap();
        assert_eq!(first(0), planned);
        assert_eq!(first(999), planned, "当前这一秒");
        assert_eq!(first(1_000), after(10_000));
    }

    #[test]
    fn next_fire_times() {
        // 按上海时区；Quartz 星期 1 是周日
        let at = |day, hour, minute| {
            time_zone()
                .with_ymd_and_hms(2026, 1, day, hour, minute, 0)
                .unwrap()
                .with_timezone(&Utc)
        };
        let next = |expression, after| next_utc(&parse(expression).unwrap(), after).unwrap();
        assert_eq!(next("0 30 2 * * ?", at(1, 2, 30)), at(2, 2, 30));
        assert_eq!(next("0 0 0 ? * 1", at(1, 2, 30)), at(4, 0, 0));
        assert_eq!(next("0 0 22-6 * * ?", at(1, 6, 0)), at(1, 22, 0));
        assert_eq!(next_times("0/10 * * * * ?", 3).unwrap().len(), 3);
        assert_eq!(next_times("0/1 * * * * ?", 10_000).unwrap().len(), 10_000);
        assert_eq!(next_times("0/1 * * * * ?", 10_001).unwrap().len(), 10_001);
        // 管理端实际创建的每日任务也必须支持 Java `ArrayList<>(10001)` 的数量。
        assert_eq!(next_times("0 0 3 * * ?", 10_001).unwrap().len(), 10_001);
    }
}
