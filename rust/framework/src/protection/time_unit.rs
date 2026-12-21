//! 时间单位，对应 Java `java.util.concurrent.TimeUnit`（`@RateLimiter#timeUnit`、`@Idempotent#timeUnit`）。

/// `@RateLimiter`、`@Idempotent` 的时间单位。换算与 Java 一致：向零截断，溢出时取上限（Java 同样饱和到
/// `Long.MAX_VALUE`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TimeUnit {
    Nanoseconds,
    Microseconds,
    Milliseconds,
    Seconds,
    Minutes,
    Hours,
    Days,
}

impl TimeUnit {
    /// 一个单位对应的纳秒数。
    const fn nanos(self) -> u128 {
        match self {
            Self::Nanoseconds => 1,
            Self::Microseconds => 1_000,
            Self::Milliseconds => 1_000_000,
            Self::Seconds => 1_000_000_000,
            Self::Minutes => 60 * 1_000_000_000,
            Self::Hours => 3_600 * 1_000_000_000,
            Self::Days => 86_400 * 1_000_000_000,
        }
    }

    /// 对应 Java `TimeUnit#toSeconds`（限流的统计窗口按它取整，不足 1 秒的部分被截断）。
    pub fn to_seconds(self, amount: u64) -> u64 {
        self.convert(amount, Self::Seconds)
    }

    /// 对应 Java `TimeUnit#toMillis`。
    pub fn to_millis(self, amount: u64) -> u64 {
        self.convert(amount, Self::Milliseconds)
    }

    fn convert(self, amount: u64, target: Self) -> u64 {
        let nanos = u128::from(amount) * self.nanos();
        u64::try_from(nanos / target.nanos()).unwrap_or(u64::MAX)
    }
}

#[cfg(test)]
mod tests {
    use super::TimeUnit;

    #[test]
    fn converts_like_java_time_unit() {
        assert_eq!(TimeUnit::Seconds.to_seconds(7), 7);
        assert_eq!(TimeUnit::Minutes.to_seconds(2), 120);
        assert_eq!(TimeUnit::Hours.to_seconds(1), 3_600);
        assert_eq!(TimeUnit::Days.to_millis(1), 86_400_000);
        // 向零截断：1500 毫秒是 1 秒，999 毫秒是 0 秒
        assert_eq!(TimeUnit::Milliseconds.to_seconds(1_500), 1);
        assert_eq!(TimeUnit::Milliseconds.to_seconds(999), 0);
        assert_eq!(TimeUnit::Microseconds.to_millis(2_500), 2);
        assert_eq!(TimeUnit::Nanoseconds.to_millis(999_999), 0);
        assert_eq!(TimeUnit::Days.to_millis(u64::MAX), u64::MAX);
    }
}
