//! 任务日志分页 `beginTime`、`endTime`（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`）的单值绑定。
//!
//! 对照 Spring 6.2 `DataBinder` 对 `LocalDateTime` 的实跑结果：全是 `Character.isWhitespace` 空白的文本按
//! null（全角空格算，不间断空格不算）；有文本时不去首尾空白，先按严格的 `yyyy-MM-dd HH:mm:ss`（不接受小数秒），
//! 失败再回退 ISO `LocalDateTime.parse`（`T` 不区分大小写，秒可省略，小数秒 0 到 9 位）。

use chrono::{NaiveDate, NaiveDateTime, NaiveTime};

/// 绑定结果。
#[derive(Debug, PartialEq, Eq)]
pub(super) enum Bound {
    Null,
    Value(NaiveDateTime),
    Invalid,
}

/// Java `Character.isWhitespace`。
fn is_java_whitespace(c: char) -> bool {
    matches!(c,
        '\u{9}'..='\u{d}' | '\u{1c}'..='\u{20}' | '\u{1680}' | '\u{2000}'..='\u{2006}'
        | '\u{2008}'..='\u{200a}' | '\u{2028}' | '\u{2029}' | '\u{205f}' | '\u{3000}')
}

pub(super) fn bind(raw: &str) -> Bound {
    if raw.chars().all(is_java_whitespace) {
        return Bound::Null;
    }
    match parse_pattern(raw.as_bytes()).or_else(|| parse_iso(raw.as_bytes())) {
        Some(value) => Bound::Value(value),
        None => Bound::Invalid,
    }
}

/// 从 `bytes` 开头读定长的十进制数字。
fn digits(bytes: &[u8], start: usize, len: usize) -> Option<u32> {
    let slice = bytes.get(start..start + len)?;
    slice.iter().try_fold(0u32, |acc, byte| {
        byte.is_ascii_digit()
            .then(|| acc * 10 + u32::from(byte - b'0'))
    })
}

fn date_at(bytes: &[u8]) -> Option<NaiveDate> {
    if bytes.get(4) != Some(&b'-') || bytes.get(7) != Some(&b'-') {
        return None;
    }
    NaiveDate::from_ymd_opt(
        i32::try_from(digits(bytes, 0, 4)?).ok()?,
        digits(bytes, 5, 2)?,
        digits(bytes, 8, 2)?,
    )
}

fn parse_pattern(bytes: &[u8]) -> Option<NaiveDateTime> {
    if bytes.len() != 19 || bytes[10] != b' ' || bytes[13] != b':' || bytes[16] != b':' {
        return None;
    }
    let time = NaiveTime::from_hms_opt(
        digits(bytes, 11, 2)?,
        digits(bytes, 14, 2)?,
        digits(bytes, 17, 2)?,
    )?;
    Some(date_at(bytes)?.and_time(time))
}

fn parse_iso(bytes: &[u8]) -> Option<NaiveDateTime> {
    if bytes.len() < 16 || !matches!(bytes[10], b'T' | b't') || bytes[13] != b':' {
        return None;
    }
    let date = date_at(bytes)?;
    let (hour, minute) = (digits(bytes, 11, 2)?, digits(bytes, 14, 2)?);
    let (second, nano) = match bytes.len() {
        16 => (0, 0),
        _ => {
            if bytes[16] != b':' {
                return None;
            }
            let second = digits(bytes, 17, 2)?;
            let rest = bytes.get(19..)?;
            let nano = match rest {
                [] => 0,
                [b'.', fraction @ ..] if fraction.len() <= 9 => {
                    let value = if fraction.is_empty() {
                        0
                    } else {
                        digits(fraction, 0, fraction.len())?
                    };
                    value * 10u32.pow(9 - fraction.len() as u32)
                }
                _ => return None,
            };
            (second, nano)
        }
    };
    Some(date.and_time(NaiveTime::from_hms_nano_opt(hour, minute, second, nano)?))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn at(value: &str) -> Bound {
        Bound::Value(NaiveDateTime::parse_from_str(value, "%Y-%m-%d %H:%M:%S").unwrap())
    }

    #[test]
    fn whitespace_only_is_null() {
        for value in ["", " ", "\u{3000}", " \t", "\u{1c}"] {
            assert_eq!(bind(value), Bound::Null, "{value:?}");
        }
        for value in ["\u{a0}", "\u{feff}", "\u{2007}"] {
            assert_eq!(bind(value), Bound::Invalid, "{value:?}");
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
            assert_eq!(bind(value), Bound::Invalid, "{value:?}");
        }
    }
}
