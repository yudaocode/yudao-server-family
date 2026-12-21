//! 查询对象的 LocalDateTime 参数绑定，对应 Spring DataBinder。
//!
//! 对照 Spring 6.2 `DataBinder` 对 `LocalDateTime` 的实跑结果：全是 `Character.isWhitespace` 空白的文本按
//! null（全角空格算，不间断空格不算）；有文本时不去首尾空白，先按严格的 `yyyy-MM-dd HH:mm:ss`（不接受小数秒），
//! 失败再回退 ISO `LocalDateTime.parse`（`T` 不区分大小写，秒可省略，小数秒 0 到 9 位）。

use super::{RequestParams, jackson, page::source_type};
use crate::common::exception::{Error, Result};
use chrono::{NaiveDateTime, NaiveTime};

const FORMAT_FIRST: &str = "@org.springframework.format.annotation.DateTimeFormat @io.swagger.v3.oas.annotations.media.Schema ";
const SCHEMA_FIRST: &str = "@io.swagger.v3.oas.annotations.media.Schema @org.springframework.format.annotation.DateTimeFormat ";

use crate::common::util::str::is_java_whitespace;

pub(crate) fn parse_iso(value: &str) -> Option<NaiveDateTime> {
    let (date, time) = value.split_once(['T', 't'])?;
    let date = jackson::parse_iso_local_date(date).ok()??;
    if !jackson::iso_local_time_ok(time) {
        return None;
    }
    let fmt = if time.len() == 5 {
        "%H:%M"
    } else {
        "%H:%M:%S%.f"
    };
    Some(
        date.and_time(NaiveTime::parse_from_str(time.strip_suffix('.').unwrap_or(time), fmt).ok()?),
    )
}

/// 严格的 yyyy-MM-dd HH:mm:ss，失败后回退 ISO_LOCAL_DATE_TIME。
pub fn parse_date_time(value: &str) -> Option<NaiveDateTime> {
    if value.len() == 19 && value.as_bytes()[10] == b' ' && value.is_ascii() {
        let date = jackson::parse_iso_local_date(&value[..10]).ok()??;
        let time = &value[11..];
        if !jackson::iso_local_time_ok(time) {
            return None;
        }
        return Some(date.and_time(NaiveTime::parse_from_str(time, "%H:%M:%S").ok()?));
    }
    parse_iso(value)
}

fn bind(raw: &str) -> std::result::Result<Option<NaiveDateTime>, ()> {
    if raw.chars().all(is_java_whitespace) {
        return Ok(None);
    }
    parse_date_time(raw).map(Some).ok_or(())
}

fn mismatch(name: &str, count: usize, annotations: &str, value: &str) -> Error {
    let source = source_type(count);
    let suffix = if annotations.is_empty() { "[]" } else { "" };
    Error::invalid_param(&format!(
        "Failed to convert property value of type '{source}' to required type 'java.time.LocalDateTime{suffix}' for property '{name}'; Failed to convert from type [java.lang.String] to type [{annotations}java.time.LocalDateTime] for value [{value}]"
    ))
}

impl RequestParams {
    /// 任务日志的 @DateTimeFormat @Schema LocalDateTime 单值。
    pub fn prop_formatted_datetime(&self, name: &str) -> Result<Option<NaiveDateTime>> {
        let values = self.all(name);
        match values.first() {
            Some(value) => {
                bind(value).map_err(|_| mismatch(name, values.len(), FORMAT_FIRST, value))
            }
            None => Ok(None),
        }
    }

    /// @Schema @DateTimeFormat LocalDateTime[]。校验全部元素，betweenIfPresent 只用前两项。
    pub fn prop_datetime_range(&self, name: &str) -> Result<[Option<NaiveDateTime>; 2]> {
        self.datetime_range(name, SCHEMA_FIRST)
    }

    /// @DateTimeFormat @Schema LocalDateTime[]，下标转换错误按 VO 声明顺序显示注解。
    pub fn prop_datetime_range_format_first(
        &self,
        name: &str,
    ) -> Result<[Option<NaiveDateTime>; 2]> {
        self.datetime_range(name, FORMAT_FIRST)
    }

    fn datetime_range(&self, name: &str, annotations: &str) -> Result<[Option<NaiveDateTime>; 2]> {
        let mut result = [None, None];
        let all = self.all(name);
        let mut length = all.len();
        if let [raw] = all.as_slice() {
            for (i, part) in raw.split(',').enumerate() {
                length = i + 1;
                let parsed = bind(crate::common::util::str::trim_space_and_c0_controls(part))
                    .map_err(|_| mismatch(name, 1, "", raw))?;
                if i < 2 {
                    result[i] = parsed;
                }
            }
        } else {
            for (i, raw) in all.iter().enumerate() {
                let parsed = bind(raw).map_err(|_| {
                    // String[] 整体转换失败，Spring 再逐项按无注解的 LocalDateTime 转换。
                    let failed = all
                        .iter()
                        .find(|s| !s.chars().all(is_java_whitespace) && parse_iso(s).is_none())
                        .unwrap_or(raw);
                    mismatch(name, all.len(), "", failed)
                })?;
                if i < 2 {
                    result[i] = parsed;
                }
            }
        }
        for (key, values) in self.indexed(name) {
            let key = key
                .strip_prefix('"')
                .and_then(|k| k.strip_suffix('"'))
                .or_else(|| key.strip_prefix('\'').and_then(|k| k.strip_suffix('\'')))
                .unwrap_or(key);
            // Integer.parseInt 在类型转换前执行。下标超出 i32 时，即使值本身非法也先报系统异常。
            let index = key
                .parse::<i32>()
                .ok()
                .and_then(|index| usize::try_from(index).ok())
                .ok_or_else(|| Error::internal("查询参数数组下标无效"))?;
            let parsed = bind(values[0]).map_err(|_| {
                mismatch(
                    &format!("{name}[{key}]"),
                    values.len(),
                    annotations,
                    values[0],
                )
            })?;
            // Spring DataBinder 默认自动扩容上限。
            if index >= 256 && index >= length {
                return Err(Error::internal("查询参数数组下标越界"));
            }
            if index < 2 {
                result[index] = parsed;
            }
        }
        Ok(result)
    }
}
#[cfg(test)]
mod tests {
    use super::*;

    fn at(value: &str) -> std::result::Result<Option<NaiveDateTime>, ()> {
        Ok(Some(
            NaiveDateTime::parse_from_str(value, "%Y-%m-%d %H:%M:%S").unwrap(),
        ))
    }

    #[test]
    fn whitespace_only_is_null() {
        for value in ["", " ", "\u{3000}", " \t", "\u{1c}"] {
            assert_eq!(bind(value), Ok(None), "{value:?}");
        }
        for value in ["\u{a0}", "\u{feff}", "\u{2007}"] {
            assert_eq!(bind(value), Err(()), "{value:?}");
        }
    }

    #[test]
    fn pattern_then_iso_fallback() {
        assert_eq!(bind("2000-01-01 00:00:00"), at("2000-01-01 00:00:00"));
        for value in [
            "2000-01-01t00:00:00",
            "2000-01-01T00:00",
            "2000-01-01T00:00:00.000000000",
        ] {
            assert_eq!(bind(value), at("2000-01-01 00:00:00"), "{value}");
        }
        for value in [
            " 2000-01-01 00:00:00",
            "2000-01-01 00:00:00\u{3000}",
            "2000-01-01 00:00:00.1",
            "2000-01-01 00:00",
            "2026-02-29T00:00",
            "2000-01-01T00:00:00.1234567891",
            "2000-01-01T24:00",
            "bad",
        ] {
            assert_eq!(bind(value), Err(()), "{value:?}");
        }
    }

    #[test]
    fn array_validates_extra_elements_and_overrides_plain_values() {
        let range = |q: &str| {
            RequestParams::from_query(q)
                .prop_datetime_range("t")
                .map_err(|error| match error {
                    Error::Service { msg, .. } => msg.into_owned(),
                    Error::Internal(source) => source.to_string(),
                })
        };
        assert!(
            range("t=2000-01-01+00:00:00,,bad")
                .unwrap_err()
                .ends_with("[2000-01-01 00:00:00,,bad]")
        );
        assert!(
            range("t=2000-01-01+00:00:00&t=&t=bad")
                .unwrap_err()
                .ends_with("[2000-01-01 00:00:00]")
        );
        assert!(range("t[2]=bad").unwrap_err().contains("property 't[2]'"));
        for key in ["-1", "2147483648", "x", "+1"] {
            assert_eq!(
                range(&format!("t[{key}]=bad")).unwrap_err(),
                "查询参数数组下标无效"
            );
        }
        assert!(
            range("t[300]=bad")
                .unwrap_err()
                .contains("property 't[300]'")
        );
        assert!(range("t[%2B1]=2000-01-01T00:00").unwrap()[1].is_some());
        let times =
            range("t=2000-01-01T00:00:00.,2000-02-01T00:00&t[0]=%2B02000-03-01t00:00").unwrap();
        assert_eq!(
            times,
            [parse_iso("2000-03-01T00:00"), parse_iso("2000-02-01T00:00")]
        );
    }
}
