//! 时间换算，对应 Java `TimestampLocalDateTimeSerializer` / `TimestampLocalDateTimeDeserializer`。
//!
//! 数据库存不带时区的 `datetime`，JSON 里是毫秒时间戳，两者按服务端时区换算。
//! 时区由 server 启动时用 [`init_time_zone`] 显式设定，与对照的 Java 服务保持一致。

use std::sync::OnceLock;

use chrono::{DateTime, LocalResult, NaiveDateTime, TimeZone, Utc};
use chrono_tz::Tz;
use serde::{Deserialize, Deserializer, Serialize, Serializer};

static TIME_ZONE: OnceLock<Tz> = OnceLock::new();

/// 未调用 [`init_time_zone`] 时（单元测试）使用的时区，与 server 的默认配置相同。
pub const DEFAULT_TIME_ZONE: Tz = chrono_tz::Asia::Shanghai;

/// 设定服务端时区。只能设定一次，重复设定时返回已生效的时区。
pub fn init_time_zone(zone: Tz) -> Tz {
    *TIME_ZONE.get_or_init(|| zone)
}

pub fn time_zone() -> Tz {
    TIME_ZONE.get().copied().unwrap_or(DEFAULT_TIME_ZONE)
}

/// 服务端时区的当前时间，写入 `create_time` 等列。
pub fn now() -> NaiveDateTime {
    Utc::now().with_timezone(&time_zone()).naive_local()
}

/// 不带时区的时间转毫秒时间戳。夏令时重叠取较早的一个，空档按 UTC 偏移兜底。
pub fn to_epoch_millis(value: NaiveDateTime) -> i64 {
    match time_zone().from_local_datetime(&value) {
        LocalResult::Single(time) | LocalResult::Ambiguous(time, _) => time.timestamp_millis(),
        LocalResult::None => value.and_utc().timestamp_millis(),
    }
}

/// 毫秒时间戳转服务端时区的不带时区时间。
pub fn from_epoch_millis(millis: i64) -> Option<NaiveDateTime> {
    DateTime::<Utc>::from_timestamp_millis(millis)
        .map(|time| time.with_timezone(&time_zone()).naive_local())
}

/// Java `LocalDateTime` 的 JSON 表示：毫秒时间戳。
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct JsonDateTime(pub NaiveDateTime);

impl From<NaiveDateTime> for JsonDateTime {
    fn from(value: NaiveDateTime) -> Self {
        Self(value)
    }
}

impl Serialize for JsonDateTime {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_i64(to_epoch_millis(self.0))
    }
}

impl<'de> Deserialize<'de> for JsonDateTime {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let millis = i64::deserialize(deserializer)?;
        from_epoch_millis(millis)
            .map(Self)
            .ok_or_else(|| serde::de::Error::custom(format!("时间戳超出范围：{millis}")))
    }
}

/// OpenAPI 里按毫秒时间戳（`int64`）描述。
impl utoipa::PartialSchema for JsonDateTime {
    fn schema() -> utoipa::openapi::RefOr<utoipa::openapi::schema::Schema> {
        <i64 as utoipa::PartialSchema>::schema()
    }
}

impl utoipa::ToSchema for JsonDateTime {}

#[cfg(test)]
mod tests {
    use chrono::NaiveDate;

    use super::{JsonDateTime, from_epoch_millis, to_epoch_millis};

    #[test]
    fn shanghai_round_trip() {
        let value = NaiveDate::from_ymd_opt(2021, 1, 5)
            .unwrap()
            .and_hms_opt(17, 3, 47)
            .unwrap();
        // 2021-01-05 17:03:47 +08:00
        assert_eq!(to_epoch_millis(value), 1_609_837_427_000);
        assert_eq!(from_epoch_millis(1_609_837_427_000), Some(value));
        assert_eq!(
            serde_json::to_string(&JsonDateTime(value)).unwrap(),
            "1609837427000"
        );
        let parsed: JsonDateTime = serde_json::from_str("1609837427000").unwrap();
        assert_eq!(parsed.0, value);
    }
}
