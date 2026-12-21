//! 按 Jackson 2.21.4 默认配置（Spring Boot 3.5 的 `ObjectMapper`）绑定单个请求体字段，供需要与 Java 逐值对齐的
//! DTO 字段用 `#[serde(default, deserialize_with = "…")]` 选用。其余字段由 [`crate::web::parse_json_body`] 的通用绑定
//! （`web::json::json_bind`）按目标类型转换，整数规则与这里的 [`whole_number`] 相同。
//!
//! 字段按原始 JSON 文本（`RawValue`）判定，数字保留词法类型：整数字面量按整数范围判断（Jackson 读成
//! `BIG_INTEGER` 的一律越界），带小数点或指数的按浮点转换后截断；列表成员里的数字保留原文（Jackson
//! `getText`）。通用绑定把这些字段所在值的请求体原文交给它们，重复的键逐次交一遍。
//!
//! 失败经 [`crate::web::parse_json_body`] 按 Java `GlobalExceptionHandler` 映射：
//! - `InvalidFormatException`：`请求参数类型错误:{值}`（值为去掉首尾空白后的原文，集合收到空白串时为空）；
//! - `MismatchedInputException`：`请求参数类型错误:{字段路径}`；
//! - 数值超出 Java 类型范围（`InputCoercionException` 被包成普通 `JsonMappingException`）、字符串转数字时长度
//!   超过 1000（`StreamReadConstraints`）：系统异常。

use std::borrow::Cow;

use chrono::NaiveDate;
use serde::Deserialize;
use serde::de::{Deserializer, Error};
use serde_json::value::RawValue;

const INVALID_FORMAT: &str = "\u{0}jackson:invalid-format:";
const MISMATCHED_INPUT: &str = "\u{0}jackson:mismatched-input:";
const INPUT_COERCION: &str = "\u{0}jackson:input-coercion";
const NUMBER_LENGTH: &str = "\u{0}jackson:number-length";
const MAPPING: &str = "\u{0}jackson:mapping:";

/// Jackson `StreamReadConstraints` 默认的数字长度上限（字符数）。
pub(super) const MAX_NUMBER_LENGTH: usize = 1000;

/// Java 17（Unicode 13）`Character.digit(char, 10)` 认的十进制数字：BMP 内 37 段，每段从这里的「0」起连续
/// 10 个码位，共 370 个（JDK 17.0.17 逐码位实测）。补充平面的数字在 Java 字符串里是代理对，不算数字。
const JAVA_DIGIT_ZEROS: [u32; 37] = [
    0x0030, 0x0660, 0x06F0, 0x07C0, 0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66, 0x0CE6,
    0x0D66, 0x0DE6, 0x0E50, 0x0ED0, 0x0F20, 0x1040, 0x1090, 0x17E0, 0x1810, 0x1946, 0x19D0, 0x1A80,
    0x1A90, 0x1B50, 0x1BB0, 0x1C40, 0x1C50, 0xA620, 0xA8D0, 0xA900, 0xA9D0, 0xA9F0, 0xAA50, 0xABF0,
    0xFF10,
];

/// [`crate::web::parse_json_body`] 识别的失败种类。
pub(super) enum Failure<'a> {
    /// 值的原文。
    InvalidFormat(&'a str),
    /// 追加在字段路径后的下标，如 `[0]`。
    MismatchedInput(&'a str),
    InputCoercion,
    NumberLength,
    /// 其它 `JsonMappingException`（如 `LocalDate.of` 的 `DateTimeException`）：系统异常，带说明。
    Mapping(&'a str),
}

pub(super) fn classify(message: &str) -> Option<Failure<'_>> {
    if let Some(value) = message.strip_prefix(INVALID_FORMAT) {
        Some(Failure::InvalidFormat(value))
    } else if let Some(suffix) = message.strip_prefix(MISMATCHED_INPUT) {
        Some(Failure::MismatchedInput(suffix))
    } else if let Some(detail) = message.strip_prefix(MAPPING) {
        Some(Failure::Mapping(detail))
    } else if message.starts_with(INPUT_COERCION) {
        Some(Failure::InputCoercion)
    } else if message.starts_with(NUMBER_LENGTH) {
        Some(Failure::NumberLength)
    } else {
        None
    }
}

pub(super) fn invalid_format<E: Error>(value: &str) -> E {
    E::custom(format_args!("{INVALID_FORMAT}{value}"))
}

pub(super) fn mismatched_input<E: Error>(suffix: &str) -> E {
    E::custom(format_args!("{MISMATCHED_INPUT}{suffix}"))
}

fn input_coercion<E: Error>() -> E {
    E::custom(INPUT_COERCION)
}

/// 字符串转数字前的长度检查（Jackson `validateIntegerLength`/`validateFPLength`，按 Java `String.length`
/// 即 UTF-16 码元计）。
pub(super) fn check_number_length<E: Error>(text: &str) -> Result<(), E> {
    if text.len() > MAX_NUMBER_LENGTH && text.encode_utf16().count() > MAX_NUMBER_LENGTH {
        return Err(E::custom(NUMBER_LENGTH));
    }
    Ok(())
}

/// Java `String.trim`：去掉首尾不大于 U+0020 的字符（Jackson 的空白判断同此）。
pub(super) fn java_trim(text: &str) -> &str {
    text.trim_matches(|c: char| c <= ' ')
}

/// 去首尾空白后为空或正好是 `null`：Jackson 对数值、布尔包装类型按 null 处理（`_checkTextualNull`）。
pub(super) fn is_null_text(text: &str) -> bool {
    let text = java_trim(text);
    text.is_empty() || text == "null"
}

/// Java `Character.digit(ch, 10)`。
fn java_digit(c: char) -> Option<i64> {
    let code = u32::from(c);
    JAVA_DIGIT_ZEROS
        .iter()
        .find(|&&zero| (zero..zero + 10).contains(&code))
        .map(|&zero| i64::from(code - zero))
}

/// Java `Long.parseLong`：可带一个 `+`/`-`，其余每个字符都要是 [`java_digit`]，按负数累加以容纳 `long` 最小值。
fn java_parse_long(text: &str) -> Option<i64> {
    let (negative, digits) = match text.as_bytes().first() {
        Some(b'-') => (true, &text[1..]),
        Some(b'+') => (false, &text[1..]),
        _ => (false, text),
    };
    if digits.is_empty() {
        return None;
    }
    let mut value: i64 = 0;
    for c in digits.chars() {
        value = value.checked_mul(10)?.checked_sub(java_digit(c)?)?;
    }
    if negative {
        Some(value)
    } else {
        value.checked_neg()
    }
}

/// 一个 JSON 值的词法类型。
pub(super) enum Token<'a> {
    Null,
    Bool,
    String(Cow<'a, str>),
    /// 没有小数点和指数的数字原文。
    Integer(&'a str),
    /// 带小数点或指数的数字原文。
    Float(&'a str),
    Array,
    Object,
}

fn token<E: Error>(raw: &RawValue) -> Result<Token<'_>, E> {
    let text = raw.get().trim_matches([' ', '\t', '\n', '\r']);
    Ok(match text.as_bytes().first() {
        Some(b'n') => Token::Null,
        Some(b't' | b'f') => Token::Bool,
        Some(b'"') => Token::String(Cow::Owned(serde_json::from_str(text).map_err(E::custom)?)),
        Some(b'[') => Token::Array,
        Some(b'{') => Token::Object,
        _ if text.contains(['.', 'e', 'E']) => Token::Float(text),
        _ => Token::Integer(text),
    })
}

/// `Integer`：整数字面量照收（越界为系统异常）；小数按 `ACCEPT_FLOAT_AS_INT` 向零截断（`1800.5` 得 1800，超出
/// `int` 范围为系统异常）；字符串去首尾空白后为空或为 `null` 得 null，长度超过 1000 为系统异常，否则按
/// `Long.parseLong` 解析（允许 `+`、Unicode 十进制数字）后再看 `int` 范围，不是整数（`"1800.0"`、`"1e3"`）或越界为
/// `InvalidFormatException`；布尔、数组、对象为 `MismatchedInputException`。
pub fn integer<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Option<i32>, D::Error> {
    whole_number(token(&Box::<RawValue>::deserialize(deserializer)?)?)
}

/// `Long`：规则同 [`integer`]，范围为 `long`。整数字面量小于 `long` 最小值时越界，同值的浮点写法
/// （`-9223372036854775809.0`）按浮点舍入后可以接受。
pub fn long<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Option<i64>, D::Error> {
    whole_number(token(&Box::<RawValue>::deserialize(deserializer)?)?)
}

/// [`integer`]、[`long`] 共用的转换，通用绑定的整数字段也用它；null 与按 null 处理的文本得 `None`。
pub(super) fn whole_number<T, E>(token: Token<'_>) -> Result<Option<T>, E>
where
    T: TryFrom<i64> + Bounded,
    E: Error,
{
    match token {
        Token::Null => Ok(None),
        Token::Integer(text) => text
            .parse::<i64>()
            .ok()
            .and_then(|value| T::try_from(value).ok())
            .map(Some)
            .ok_or_else(input_coercion),
        Token::Float(text) => {
            let value = text.parse::<f64>().map_err(E::custom)?;
            // Jackson：`d < MIN || d > MAX` 报越界，边界值本身可以（`long` 的上界是 2^63，转换时饱和）
            if !(T::MIN..=T::MAX).contains(&value) {
                return Err(input_coercion());
            }
            // 范围已校验，`as` 只做向零截断
            T::try_from(value as i64)
                .map(Some)
                .map_err(|_| input_coercion())
        }
        Token::String(text) => {
            // `_checkTextualNull`：去空白后正好是 `null` 时得 null
            if is_null_text(&text) {
                return Ok(None);
            }
            let text = java_trim(&text);
            check_number_length(text)?;
            java_parse_long(text)
                .and_then(|value| T::try_from(value).ok())
                .map(Some)
                .ok_or_else(|| invalid_format(text))
        }
        Token::Bool | Token::Array | Token::Object => Err(mismatched_input("")),
    }
}

/// 绑定目标的浮点范围（Java `MIN_INT_D`/`MAX_INT_D`、`MIN_LONG_D`/`MAX_LONG_D`）。
pub(super) trait Bounded {
    const MIN: f64;
    const MAX: f64;
}

impl Bounded for i32 {
    const MIN: f64 = i32::MIN as f64;
    const MAX: f64 = i32::MAX as f64;
}

impl Bounded for i64 {
    const MIN: f64 = i64::MIN as f64;
    const MAX: f64 = i64::MAX as f64;
}

/// `List<String>`：数组成员为字符串照收、null 保留、数字和布尔取原文（Jackson `getText`，如 `1e3`、`1.50`、
/// `-0` 原样），成员为数组、对象时为 `MismatchedInputException`（路径带下标）；整个值为空白字符串时为
/// `InvalidFormatException`（值为空），其它字符串、数字、布尔、对象为 `MismatchedInputException`
/// （`ACCEPT_SINGLE_VALUE_AS_ARRAY` 默认关闭）。
pub fn string_list<'de, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<Option<Vec<Option<String>>>, D::Error> {
    let raw = Box::<RawValue>::deserialize(deserializer)?;
    match token(&raw)? {
        Token::Null => Ok(None),
        Token::Array => serde_json::from_str::<Vec<Box<RawValue>>>(raw.get())
            .map_err(D::Error::custom)?
            .iter()
            .enumerate()
            .map(|(index, item)| match token(item)? {
                Token::Null => Ok(None),
                Token::String(text) => Ok(Some(text.into_owned())),
                Token::Integer(text) | Token::Float(text) => Ok(Some(text.to_owned())),
                Token::Bool => Ok(Some(item.get().trim().to_owned())),
                Token::Array | Token::Object => Err(mismatched_input(&format!("[{index}]"))),
            })
            .collect::<Result<Vec<_>, _>>()
            .map(Some),
        Token::String(text) if java_trim(&text).is_empty() => Err(invalid_format("")),
        _ => Err(mismatched_input("")),
    }
}

fn mapping<E: Error>(detail: impl std::fmt::Display) -> E {
    E::custom(format_args!("{MAPPING}{detail}"))
}

/// `LocalDate.ofEpochDay` 接受的纪元日范围（`EPOCH_DAY` 的 `ValueRange`）。
const EPOCH_DAY_RANGE: std::ops::RangeInclusive<i64> = -365_243_219_162..=365_241_780_471;
/// `LocalDate` 的年份范围（`Year.MIN_VALUE`..`Year.MAX_VALUE`）。
const JAVA_YEAR_RANGE: std::ops::RangeInclusive<i64> = -999_999_999..=999_999_999;

/// 公历日期（Java 年份范围内）；chrono 放不下的（年份超过 ±262143）返回 `Err(())`。
fn naive_date(year: i64, month: u32, day: u32) -> Result<Option<NaiveDate>, ()> {
    if !JAVA_YEAR_RANGE.contains(&year) || !(1..=12).contains(&month) || !(1..=31).contains(&day) {
        return Ok(None);
    }
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let days = match month {
        2 if leap => 29,
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    };
    if day > days {
        return Ok(None);
    }
    let year = i32::try_from(year).map_err(|_| ())?;
    NaiveDate::from_ymd_opt(year, month, day)
        .map(Some)
        .ok_or(())
}

/// 固定位数的 ASCII 数字（`DateTimeFormatter` 的 `DecimalStyle.STANDARD` 只认 `0`～`9`）。
fn ascii_digits(text: &str, len: usize) -> Option<u32> {
    (text.len() == len && text.bytes().all(|b| b.is_ascii_digit()))
        .then(|| text.parse().ok())
        .flatten()
}

/// Java `DateTimeFormatter.ISO_LOCAL_DATE`（`ResolverStyle.STRICT`）：年份 4 位，超过 4 位要带符号（`+12000`，
/// 最多 10 位），负年份带 `-`；月、日各 2 位。返回 `Ok(None)` 表示解析失败，`Err(())` 表示合法但 chrono 放不下。
pub(crate) fn parse_iso_local_date(text: &str) -> Result<Option<NaiveDate>, ()> {
    let (negative, body) = match text.as_bytes().first() {
        Some(b'-') => (true, &text[1..]),
        Some(b'+') => (false, &text[1..]),
        _ => (false, text),
    };
    let signed = body.len() != text.len();
    let Some(year_len) = body.find('-') else {
        return Ok(None);
    };
    let year_text = &body[..year_len];
    let year_ok = year_text.bytes().all(|b| b.is_ascii_digit())
        && match (signed, negative) {
            (false, _) => year_len == 4,
            (true, true) => (4..=10).contains(&year_len),
            (true, false) => (5..=10).contains(&year_len),
        };
    if !year_ok {
        return Ok(None);
    }
    let rest = &body[year_len + 1..];
    let (Some(month), Some(day)) = (
        rest.get(..2).and_then(|m| ascii_digits(m, 2)),
        rest.get(3..).and_then(|d| ascii_digits(d, 2)),
    ) else {
        return Ok(None);
    };
    if rest.as_bytes().get(2) != Some(&b'-') {
        return Ok(None);
    }
    let year: i64 = year_text.parse().map_err(|_| ())?;
    naive_date(if negative { -year } else { year }, month, day)
}

/// Java `DateTimeFormatter.ISO_LOCAL_TIME`：`HH:mm[:ss[.f]]`，小数 0～9 位（可以只有小数点）。
pub(crate) fn iso_local_time_ok(text: &str) -> bool {
    let field = |part: Option<&str>, max: u32| {
        part.and_then(|p| ascii_digits(p, 2))
            .is_some_and(|value| value <= max)
    };
    let mut parts = text.splitn(3, ':');
    if !field(parts.next(), 23) || !field(parts.next(), 59) {
        return false;
    }
    let Some(seconds) = parts.next() else {
        return true;
    };
    let (whole, fraction) = match seconds.split_once('.') {
        Some((whole, fraction)) => (whole, Some(fraction)),
        None => (seconds, None),
    };
    field(Some(whole), 59)
        && fraction.is_none_or(|f| f.len() <= 9 && f.bytes().all(|b| b.is_ascii_digit()))
}

/// Jackson `LocalDateDeserializer` 的字符串分支（默认格式）：长于 10 且第 11 个字符为 `T` 时去掉结尾的一个 `Z`，
/// 按 `ISO_LOCAL_DATE_TIME` 解析后取日期；否则按 `ISO_LOCAL_DATE`。
fn parse_local_date_text(text: &str) -> Result<Option<NaiveDate>, ()> {
    if text.len() > 10 && text.as_bytes()[10] == b'T' {
        let text = text.strip_suffix('Z').unwrap_or(text);
        let (date, time) = (&text[..10], &text[11..]);
        if !iso_local_time_ok(time) {
            return Ok(None);
        }
        return parse_iso_local_date(date);
    }
    parse_iso_local_date(text)
}

/// 数组里的一个记号（只区分 `LocalDateDeserializer` 用到的几类）。
#[derive(Debug, PartialEq)]
enum ArrayToken<'a> {
    Int(&'a str),
    EndArray,
    Other(&'static str),
}

/// 逐个读出数组原文里的记号（原文是合法 JSON；读完后为外层的记号，不会是数组结尾）。
struct ArrayTokens<'a> {
    text: &'a str,
    position: usize,
}

impl<'a> ArrayTokens<'a> {
    fn next(&mut self) -> ArrayToken<'a> {
        let bytes = self.text.as_bytes();
        while let Some(&b) = bytes.get(self.position) {
            if matches!(b, b' ' | b'\t' | b'\n' | b'\r' | b',' | b':') {
                self.position += 1;
            } else {
                break;
            }
        }
        let Some(&b) = bytes.get(self.position) else {
            return ArrayToken::Other("END_OBJECT");
        };
        let start = self.position;
        self.position += 1;
        match b {
            b'[' => ArrayToken::Other("START_ARRAY"),
            b']' => ArrayToken::EndArray,
            b'{' => ArrayToken::Other("START_OBJECT"),
            b'}' => ArrayToken::Other("END_OBJECT"),
            b'"' => {
                while let Some(&c) = bytes.get(self.position) {
                    self.position += 1;
                    match c {
                        b'\\' => self.position += 1,
                        b'"' => break,
                        _ => {}
                    }
                }
                ArrayToken::Other("VALUE_STRING")
            }
            b't' | b'f' | b'n' => {
                while bytes
                    .get(self.position)
                    .is_some_and(u8::is_ascii_alphabetic)
                {
                    self.position += 1;
                }
                ArrayToken::Other(match b {
                    b't' => "VALUE_TRUE",
                    b'f' => "VALUE_FALSE",
                    _ => "VALUE_NULL",
                })
            }
            _ => {
                while bytes
                    .get(self.position)
                    .is_some_and(|c| matches!(c, b'0'..=b'9' | b'-' | b'+' | b'.' | b'e' | b'E'))
                {
                    self.position += 1;
                }
                let number = &self.text[start..self.position];
                if number.contains(['.', 'e', 'E']) {
                    ArrayToken::Other("VALUE_NUMBER_FLOAT")
                } else {
                    ArrayToken::Int(number)
                }
            }
        }
    }
}

/// `p.getIntValue()`：超出 `int` 为 `InputCoercionException`（系统异常）。
fn int_value<E: Error>(text: &str) -> Result<i32, E> {
    text.parse::<i64>()
        .ok()
        .and_then(|value| i32::try_from(value).ok())
        .ok_or_else(input_coercion)
}

/// 对应 TimestampLocalDateTimeDeserializer。ISO 分支有偏移时先换算为服务时区，
/// 无偏移时保留本地时间。时间戳为毫秒，字符串以外的值按原始记号判断。
pub fn local_date_time<'de, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<Option<crate::common::util::time::JsonDateTime>, D::Error> {
    use crate::common::util::{
        str::is_hutool_blank,
        time::{JsonDateTime, from_epoch_millis},
    };
    let raw = Box::<RawValue>::deserialize(deserializer)?;
    let invalid = || mapping::<D::Error>("日期时间解析失败");
    let text = match token(&raw)? {
        Token::Null => return Ok(None),
        Token::String(value) => value,
        Token::Integer(value) => Cow::Borrowed(value),
        _ => return Err(invalid()),
    };
    if text.chars().all(is_hutool_blank) {
        return Ok(None);
    }
    let text = java_trim(&text);
    let digits = text.strip_prefix('-').unwrap_or(text);
    let time = if !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()) {
        text.parse().ok().and_then(from_epoch_millis)
    } else if text.contains('T') {
        iso_date_time(text)
    } else {
        // DateUtil.parse 常见的日期及日期时间写法。
        let normalized = text.replace(['/', '.'].as_slice(), "-");
        chrono::NaiveDateTime::parse_from_str(text, "%Y-%m-%d %H:%M:%S%.f")
            .ok()
            .or_else(|| {
                chrono::NaiveDateTime::parse_from_str(&normalized, "%Y-%m-%d %H:%M:%S").ok()
            })
            .or_else(|| chrono::NaiveDateTime::parse_from_str(&normalized, "%Y-%m-%d %H:%M").ok())
            .or_else(|| {
                NaiveDate::parse_from_str(&normalized, "%Y-%m-%d")
                    .ok()?
                    .and_hms_opt(0, 0, 0)
            })
    };
    time.map(|t| Some(JsonDateTime(t))).ok_or_else(invalid)
}

fn iso_date_time(text: &str) -> Option<chrono::NaiveDateTime> {
    use crate::common::util::time::time_zone;
    use crate::web::datetime::parse_iso;
    use chrono::{FixedOffset, TimeZone};
    let (value, zone) = match text.split_once('[') {
        Some((value, id)) => (
            value,
            Some(id.strip_suffix(']')?.parse::<chrono_tz::Tz>().ok()?),
        ),
        None => (text, None),
    };
    let (_, time) = value.split_once(['T', 't'])?;
    let Some(index) = time.find(['+', '-', 'z', 'Z']) else {
        return if zone.is_none() {
            parse_iso(value)
        } else {
            None
        };
    };
    let offset = &time[index..];
    let local = parse_iso(&value[..value.len() - offset.len()])?;
    let seconds = if matches!(offset, "Z" | "z") {
        0
    } else {
        let sign = match offset.as_bytes()[0] {
            b'+' => 1,
            b'-' => -1,
            _ => return None,
        };
        let mut parts = offset[1..].split(':');
        let hour = ascii_digits(parts.next()?, 2)?;
        let minute = ascii_digits(parts.next()?, 2)?;
        let second = match parts.next() {
            Some(v) => ascii_digits(v, 2)?,
            None => 0,
        };
        if parts.next().is_some() || minute > 59 || second > 59 {
            return None;
        }
        sign * ((hour * 60 + minute) * 60 + second) as i32
    };
    if seconds.abs() > 18 * 3600 {
        return None;
    }
    let instant = FixedOffset::east_opt(seconds)?
        .from_local_datetime(&local)
        .single()?;
    Some(instant.with_timezone(&time_zone()).naive_local())
}

#[cfg(test)]
#[test]
fn date_time_matches_timestamp_deserializer() {
    use crate::common::util::time::{JsonDateTime, from_epoch_millis};
    #[derive(Deserialize)]
    struct Body {
        #[serde(deserialize_with = "local_date_time")]
        value: Option<JsonDateTime>,
    }
    let read = |value: &str| {
        crate::web::parse_json_body::<Body>(
            serde_json::json!({"value":value}).to_string().as_bytes(),
        )
        .map(|b| b.value.map(|t| t.0))
    };
    for v in [
        "0",
        "1970-01-01T00:00z",
        "1970-01-01T05:30+05:30[Asia/Kolkata]",
        "1970-01-01t09:00+09:00[Asia/Tokyo]",
    ] {
        assert_eq!(read(v).unwrap(), from_epoch_millis(0), "{v}");
    }
    for v in [
        "2099-01-01T10:20+08",
        "2099-01-01T10:20+0800",
        "2099-01-01T02:20:30z[utc]",
        "2099-01-01t02:20:30",
    ] {
        assert!(matches!(read(v), Err(crate::Error::Internal(_))), "{v}");
    }
    for v in ["\u{feff}", "\u{00a0}\u{3164}"] {
        assert!(read(v).unwrap().is_none());
    }
    assert_eq!(
        read("2099-01-01T10:20:30.123456789")
            .unwrap()
            .unwrap()
            .and_utc()
            .timestamp_subsec_nanos(),
        123456789
    );
}

/// `LocalDate`（Jackson 2.21.4 `LocalDateDeserializer`，默认宽松）。规则与错误按 Java 探针（JDK 17.0.17，
/// `nodejs/src/framework/web/testdata/local-date-java-probe.tsv` 的 DESER 行）：
/// - null、去首尾空白（`String.trim`）后为空的字符串、空数组得 null；
/// - 字符串见 [`parse_local_date_text`]，失败为 `InvalidFormatException`（值为去空白后的原文）；
/// - 整数为纪元日（`LocalDate.ofEpochDay`），超出 `long` 或纪元日范围为系统异常；
/// - 数组：首个记号要是整数（否则 `MismatchedInputException`），年取 `getIntValue`，月、日各取
///   `nextIntValue(-1)`（不是整数时为 -1，记号照样读过），再要求数组结尾（否则 `MismatchedInputException`），
///   最后 `LocalDate.of` 不合法为系统异常；超出 `int` 为系统异常；
/// - 小数、布尔、对象为 `MismatchedInputException`（「Expected array or string」）。
///
/// Java 合法而 chrono 放不下的日期（年份超过 ±262143）按系统异常（数据库的 DATE 同样存不下）。
pub fn local_date<'de, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<Option<crate::common::util::time::JsonDate>, D::Error> {
    let raw = Box::<RawValue>::deserialize(deserializer)?;
    let unrepresentable = || mapping::<D::Error>("日期超出可表示的范围");
    let date = match token(&raw)? {
        Token::Null => return Ok(None),
        Token::String(text) => {
            let text = java_trim(&text);
            if text.is_empty() {
                return Ok(None);
            }
            parse_local_date_text(text)
                .map_err(|()| unrepresentable())?
                .ok_or_else(|| invalid_format(text))?
        }
        Token::Integer(text) => {
            let day = text.parse::<i64>().map_err(|_| input_coercion())?;
            if !EPOCH_DAY_RANGE.contains(&day) {
                return Err(mapping(format!("Invalid value for EpochDay: {day}")));
            }
            NaiveDate::from_ymd_opt(1970, 1, 1)
                .zip(chrono::TimeDelta::try_days(day))
                .and_then(|(epoch, delta)| epoch.checked_add_signed(delta))
                .ok_or_else(unrepresentable)?
        }
        Token::Array => {
            let mut tokens = ArrayTokens {
                text: raw.get().trim_matches([' ', '\t', '\n', '\r']),
                position: 1,
            };
            let year = match tokens.next() {
                ArrayToken::EndArray => return Ok(None),
                ArrayToken::Int(text) => int_value::<D::Error>(text)?,
                ArrayToken::Other(_) => return Err(mismatched_input("")),
            };
            let mut next_int = || match tokens.next() {
                ArrayToken::Int(text) => int_value::<D::Error>(text),
                _ => Ok(-1),
            };
            let month = next_int()?;
            let day = next_int()?;
            if tokens.next() != ArrayToken::EndArray {
                return Err(mismatched_input(""));
            }
            let (Ok(month), Ok(day)) = (u32::try_from(month), u32::try_from(day)) else {
                return Err(mapping(format!("Invalid date: [{year},{month},{day}]")));
            };
            naive_date(i64::from(year), month, day)
                .map_err(|()| unrepresentable())?
                .ok_or_else(|| mapping(format!("Invalid date: [{year},{month},{day}]")))?
        }
        Token::Float(_) | Token::Bool | Token::Object => return Err(mismatched_input("")),
    };
    Ok(Some(crate::common::util::time::JsonDate(date)))
}

#[cfg(test)]
mod local_date_tests {
    use serde::Deserialize;

    use crate::common::exception::Error;
    use crate::common::util::time::JsonDate;
    use crate::web::parse_json_body;

    #[derive(Debug, Deserialize)]
    #[serde(rename_all = "camelCase")]
    struct Form {
        #[serde(default, deserialize_with = "super::local_date")]
        birth_date: Option<JsonDate>,
    }

    /// Node.js 车道的 Java 探针（JDK 17.0.17、Jackson 2.21.4，`LocalDateProbe$SaveReqVO.birthDate`）逐行对照：
    /// 成功行比较日期，`InvalidFormatException`、`MismatchedInputException` 为 400，`JsonMappingException`
    /// 为系统异常。`+999999999-12-31` 等 chrono 放不下的日期 Java 接受、Rust 为系统异常（单列）。
    #[test]
    fn matches_java_probe() {
        let probe = include_str!(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/fixtures/web/local-date-java-probe.tsv"
        ));
        let mut checked = 0;
        for line in probe.lines().filter(|line| line.starts_with("DESER\t")) {
            let mut fields = line.splitn(4, '\t').skip(1);
            let (input, outcome, detail) = (
                fields.next().unwrap(),
                fields.next().unwrap(),
                fields.next().unwrap_or_default(),
            );
            let body = format!("{{\"birthDate\":{input}}}");
            let result = parse_json_body::<Form>(body.as_bytes());
            match (outcome, result) {
                ("OK", Ok(form)) => {
                    // chrono 与 Java 都给超过 4 位的年份加 `+`，这里统一去掉再比
                    let got = form
                        .birth_date
                        .map(|date| date.0.to_string().trim_start_matches('+').to_owned());
                    let want =
                        (detail != "null").then(|| detail.trim_start_matches('+').to_owned());
                    assert_ne!(detail, "+999999999-12-31", "{input} 应超出 chrono 范围");
                    assert_eq!(got, want, "{input}");
                }
                ("OK", Err(Error::Internal(_))) if detail == "+999999999-12-31" => {}
                ("ERR", Err(error)) => {
                    let internal = detail.starts_with("JsonMappingException");
                    match error {
                        Error::Internal(_) => assert!(internal, "{input} 应为 400：{detail}"),
                        Error::Service { code, ref msg, .. } => {
                            assert!(!internal && code == 400, "{input}：{code} {msg}");
                            if detail.starts_with("InvalidFormatException") {
                                let value = detail
                                    .split_once("from String \"")
                                    .and_then(|(_, rest)| rest.split_once("\":"))
                                    .map(|(value, _)| value)
                                    .unwrap();
                                assert_eq!(msg, &format!("请求参数类型错误:{value}"), "{input}");
                            } else {
                                assert_eq!(msg, "请求参数类型错误:birthDate", "{input}");
                            }
                        }
                    }
                }
                (outcome, result) => panic!("{input}：期望 {outcome} {detail}，实际 {result:?}"),
            }
            checked += 1;
        }
        assert_eq!(checked, 81);
    }
}

#[cfg(test)]
mod tests {
    use serde::Deserialize;

    use crate::common::exception::Error;
    use crate::web::parse_json_body;

    /// 字段类型对照 Java `OAuth2ClientSaveReqVO`；期望值来自 Jackson 2.21.4 的实测（JDK 17、默认 `ObjectMapper`
    /// 关闭 `FAIL_ON_UNKNOWN_PROPERTIES`）。`name` 是普通字段，走通用绑定。
    #[derive(Debug, Deserialize, PartialEq)]
    #[serde(rename_all = "camelCase")]
    struct Form {
        #[serde(default, deserialize_with = "super::long")]
        id: Option<i64>,
        #[serde(default, deserialize_with = "super::integer")]
        seconds: Option<i32>,
        #[serde(default, deserialize_with = "super::string_list")]
        uris: Option<Vec<Option<String>>>,
        #[serde(default)]
        name: Option<String>,
    }

    fn parse(body: &str) -> Result<Form, String> {
        parse_json_body::<Form>(body.as_bytes()).map_err(|error| match error {
            Error::Service { code, msg } => format!("{code} {msg}"),
            Error::Internal(_) => "500".to_owned(),
        })
    }

    fn seconds(body: &str) -> Result<Option<i32>, String> {
        parse(body).map(|form| form.seconds)
    }

    #[test]
    fn integer_follows_jackson() {
        for (input, expected) in [
            ("1800", Some(1800)),
            ("1800.0", Some(1800)),
            ("1800.5", Some(1800)),
            ("-1.5", Some(-1)),
            ("-0.0", Some(0)),
            ("1e3", Some(1000)),
            ("-2147483648", Some(i32::MIN)),
            ("\"1800\"", Some(1800)),
            ("\" 1800 \"", Some(1800)),
            ("\"+5\"", Some(5)),
            ("\" +7 \"", Some(7)),
            ("\"05\"", Some(5)),
            ("\"\"", None),
            ("\"  \"", None),
            ("\"\\t\"", None),
            ("null", None),
            // `_checkTextualNull`：去首尾空白后正好是 null
            ("\"null\"", None),
            ("\" null \"", None),
            ("\"\\tnull\\n\"", None),
            ("\"\\u0000null\"", None),
            // `Integer.parseInt` 认 Unicode 十进制数字（阿拉伯-印度、全角、天城文），可与 ASCII 混用
            ("\"\u{661}\u{662}\"", Some(12)),
            ("\"\u{ff11}\u{ff12}\"", Some(12)),
            ("\"1\u{662}\"", Some(12)),
            ("\"+\u{661}\"", Some(1)),
            ("\"-\u{ff11}\u{ff12}\"", Some(-12)),
            ("\"\u{660}\"", Some(0)),
            ("\"\u{966}\u{967}\"", Some(1)),
            (
                "\"\u{ff12}\u{ff11}\u{ff14}\u{ff17}\u{ff14}\u{ff18}\u{ff13}\u{ff16}\u{ff14}\u{ff17}\"",
                Some(i32::MAX),
            ),
            ("\"-2147483648\"", Some(i32::MIN)),
        ] {
            assert_eq!(
                seconds(&format!(r#"{{"seconds":{input}}}"#)),
                Ok(expected),
                "{input}"
            );
        }
        for (input, expected) in [
            ("\"1800.0\"", "400 请求参数类型错误:1800.0"),
            ("\"1800.5\"", "400 请求参数类型错误:1800.5"),
            ("\" 1.5 \"", "400 请求参数类型错误:1.5"),
            ("\"1e3\"", "400 请求参数类型错误:1e3"),
            ("\"2147483648\"", "400 请求参数类型错误:2147483648"),
            ("\"-2147483649\"", "400 请求参数类型错误:-2147483649"),
            ("\"abc\"", "400 请求参数类型错误:abc"),
            ("\"-\"", "400 请求参数类型错误:-"),
            ("\"+\"", "400 请求参数类型错误:+"),
            ("\"++1\"", "400 请求参数类型错误:++1"),
            ("\"+-1\"", "400 请求参数类型错误:+-1"),
            ("\"0x10\"", "400 请求参数类型错误:0x10"),
            ("\"\u{3000}\"", "400 请求参数类型错误:\u{3000}"),
            ("\"NULL\"", "400 请求参数类型错误:NULL"),
            ("\"Null\"", "400 请求参数类型错误:Null"),
            ("\"nul\"", "400 请求参数类型错误:nul"),
            ("\"null1\"", "400 请求参数类型错误:null1"),
            ("\"\u{3000}null\"", "400 请求参数类型错误:\u{3000}null"),
            // 补充平面的数字（Java 里是代理对）、上标、罗马数字、全角字母都不是十进制数字
            ("\"\u{1d7cf}\"", "400 请求参数类型错误:\u{1d7cf}"),
            ("\"\u{b2}\"", "400 请求参数类型错误:\u{b2}"),
            ("\"\u{2160}\"", "400 请求参数类型错误:\u{2160}"),
            ("\"\u{ff21}\"", "400 请求参数类型错误:\u{ff21}"),
            (
                "\"\u{ff12}\u{ff11}\u{ff14}\u{ff17}\u{ff14}\u{ff18}\u{ff13}\u{ff16}\u{ff14}\u{ff18}\"",
                "400 请求参数类型错误:\u{ff12}\u{ff11}\u{ff14}\u{ff17}\u{ff14}\u{ff18}\u{ff13}\u{ff16}\u{ff14}\u{ff18}",
            ),
            ("true", "400 请求参数类型错误:seconds"),
            ("[1]", "400 请求参数类型错误:seconds"),
            ("{}", "400 请求参数类型错误:seconds"),
            ("2147483648", "500"),
            ("-2147483649", "500"),
            ("-2147483649.0", "500"),
            ("2147483648.0", "500"),
            ("2147483647.9", "500"),
            ("-2147483648.5", "500"),
            ("1e20", "500"),
            ("-9223372036854775809", "500"),
        ] {
            assert_eq!(
                seconds(&format!(r#"{{"seconds":{input}}}"#)),
                Err(expected.to_owned()),
                "{input}"
            );
        }
    }

    #[test]
    fn long_follows_jackson() {
        let id = |input: &str| parse(&format!(r#"{{"id":{input}}}"#)).map(|form| form.id);
        for (input, expected) in [
            ("1.0", Some(1)),
            ("1.5", Some(1)),
            ("\" 7 \"", Some(7)),
            ("\"\"", None),
            ("\" null \"", None),
            ("\"\u{661}\u{662}\"", Some(12)),
            ("\"-2147483649\"", Some(-2_147_483_649)),
            (
                "\"\u{ff12}\u{ff11}\u{ff14}\u{ff17}\u{ff14}\u{ff18}\u{ff13}\u{ff16}\u{ff14}\u{ff18}\"",
                Some(2_147_483_648),
            ),
            ("\"-9223372036854775808\"", Some(i64::MIN)),
            ("\"9223372036854775807\"", Some(i64::MAX)),
            ("-2147483649", Some(-2_147_483_649)),
            ("2147483648.0", Some(2_147_483_648)),
            // 边界：整数字面量与同值的浮点写法
            ("-9223372036854775808", Some(i64::MIN)),
            ("-9223372036854775808.0", Some(i64::MIN)),
            ("-9223372036854775808e0", Some(i64::MIN)),
            // 浮点按 double 舍入到 -2^63 后可以接受
            ("-9223372036854775809.0", Some(i64::MIN)),
            ("-92233720368547758090e-1", Some(i64::MIN)),
            ("9223372036854775807", Some(i64::MAX)),
            ("9223372036854775807.0", Some(i64::MAX)),
            // 2^63 等于 `MAX_LONG_D`，按 `(long)` 饱和
            ("9223372036854775808.0", Some(i64::MAX)),
        ] {
            assert_eq!(id(input), Ok(expected), "{input}");
        }
        for (input, expected) in [
            ("\"1.0\"", "400 请求参数类型错误:1.0"),
            (
                "\"9223372036854775808\"",
                "400 请求参数类型错误:9223372036854775808",
            ),
            (
                "\"-9223372036854775809\"",
                "400 请求参数类型错误:-9223372036854775809",
            ),
            (
                "\"99999999999999999999\"",
                "400 请求参数类型错误:99999999999999999999",
            ),
            ("\"NULL\"", "400 请求参数类型错误:NULL"),
            ("true", "400 请求参数类型错误:id"),
            // 整数字面量越界（Jackson 读成 BIG_INTEGER），不论正负
            ("9223372036854775808", "500"),
            ("-9223372036854775809", "500"),
            ("-9223372036854776833", "500"),
            ("18446744073709551616", "500"),
            ("-18446744073709551616", "500"),
            // 浮点舍入后仍小于 -2^63（相邻的 double 是 -2^63-2048）或大于 2^63
            ("-9223372036854776833.0", "500"),
            ("-9223372036854777856.0", "500"),
            ("1e19", "500"),
        ] {
            assert_eq!(id(input), Err(expected.to_owned()), "{input}");
        }
    }

    /// 普通字段需要转换时与重复的键：逐值字段拿到的仍是请求体原文，词法类型不丢。
    #[test]
    fn generic_fields_keep_number_literals() {
        let form = |body: &str| parse(body).map(|form| (form.id, form.name, form.uris));
        // `name` 收到数字要按 Jackson 转成文本
        assert_eq!(
            form(r#"{"name":12,"id":-9223372036854775809}"#),
            Err("500".to_owned())
        );
        assert_eq!(
            form(r#"{"name":12,"id":-9223372036854775809.0,"uris":[1e3,-0]}"#),
            Ok((
                Some(i64::MIN),
                Some("12".to_owned()),
                Some(vec![Some("1e3".to_owned()), Some("-0".to_owned())])
            ))
        );
        // 重复的键：Jackson 逐次绑定，任一次失败即失败，全部成功才取最后一次（r5/probe6.out）
        assert_eq!(
            form(r#"{"id":-9223372036854775809,"id":1}"#),
            Err("500".to_owned())
        );
        assert_eq!(
            form(r#"{"id":"x","id":1}"#),
            Err("400 请求参数类型错误:x".to_owned())
        );
        assert_eq!(
            form(r#"{"id":1,"id":-9223372036854775809}"#),
            Err("500".to_owned())
        );
        assert_eq!(
            form(r#"{"uris":[-9223372036854775809],"uris":[1.50]}"#),
            Ok((None, None, Some(vec![Some("1.50".to_owned())])))
        );
    }

    #[test]
    fn string_list_follows_jackson() {
        let uris = |input: &str| parse(&format!(r#"{{"uris":{input}}}"#)).map(|form| form.uris);
        assert_eq!(
            uris(r#"[1, true, null, 1.5, "", "x"]"#),
            Ok(Some(vec![
                Some("1".into()),
                Some("true".into()),
                None,
                Some("1.5".into()),
                Some(String::new()),
                Some("x".into()),
            ]))
        );
        // 数字成员取原文（Jackson `getText`）
        assert_eq!(
            uris("[-9223372036854775809, 18446744073709551616, 1e3, 1.50, -0, 1E+2]"),
            Ok(Some(
                [
                    "-9223372036854775809",
                    "18446744073709551616",
                    "1e3",
                    "1.50",
                    "-0",
                    "1E+2"
                ]
                .map(|text| Some(text.to_owned()))
                .to_vec()
            ))
        );
        assert_eq!(uris("null"), Ok(None));
        assert_eq!(uris("[]"), Ok(Some(vec![])));
        for blank in ["\"\"", "\"  \"", "\"\\t\""] {
            assert_eq!(
                uris(blank),
                Err("400 请求参数类型错误:".to_owned()),
                "{blank}"
            );
        }
        for (input, expected) in [
            ("\"http://a\"", "uris"),
            ("\"1\"", "uris"),
            ("\"\u{3000}\"", "uris"),
            ("1", "uris"),
            ("true", "uris"),
            ("{}", "uris"),
            ("[[1]]", "uris[0]"),
            ("[\"a\", {}]", "uris[1]"),
        ] {
            assert_eq!(
                uris(input),
                Err(format!("400 请求参数类型错误:{expected}")),
                "{input}"
            );
        }
    }

    /// 字符串转数字先查长度（Jackson `validateIntegerLength`，r7/probe7.out 的 len-long-string-*）：去首尾空白后
    /// 超过 1000 个字符为系统异常，正好 1000 个按普通字符串转换。
    #[test]
    fn string_number_length_follows_jackson() {
        let digits = |count: usize| "1".repeat(count);
        let id = |input: String| parse(&format!(r#"{{"id":"{input}"}}"#)).map(|form| form.id);
        assert_eq!(
            id(digits(1000)),
            Err(format!("400 请求参数类型错误:{}", digits(1000)))
        );
        assert_eq!(id(digits(1001)), Err("500".to_owned()));
        assert_eq!(
            id(format!(" {} ", digits(1000))),
            Err(format!("400 请求参数类型错误:{}", digits(1000)))
        );
        // 符号也计入长度；不是数字的长串同样先报长度
        assert_eq!(id(format!("-{}", digits(1000))), Err("500".to_owned()));
        assert_eq!(
            seconds(&format!(r#"{{"seconds":"{}"}}"#, "a".repeat(1001))),
            Err("500".to_owned())
        );
    }

    /// 值开始后才出现语法错误：期望值取自 `tests/fixtures/web/jackson-binding.java.out` 的 `broken-*`（同类型的 `Integer`、
    /// `Long`、`List<String>` 字段，Jackson 2.21.4 实测）。`Integer`、`Long` 遇到对象、数组的起始记号即报类型错误，
    /// 字符串集合逐个成员判定，读完的成员都通过时才报语法错误。
    #[test]
    fn later_syntax_error_follows_jackson() {
        for (body, expected) in [
            (r#"{"seconds":{"a":1,"#, "400 请求参数类型错误:seconds"),
            (r#"{"seconds":[1,"#, "400 请求参数类型错误:seconds"),
            (r#"{"id":{"a":"#, "400 请求参数类型错误:id"),
            (r#"{"uris":{"a":"#, "400 请求参数类型错误:uris"),
            (r#"{"uris":["a",{"b":1},"#, "400 请求参数类型错误:uris[1]"),
            (r#"{"uris":["a",[1,"#, "400 请求参数类型错误:uris[1]"),
            (r#"{"uris":["a",1,"#, "500"),
            (r#"{"uris":["a",01]}"#, "500"),
            (r#"{"uris":["a"],"x":{"#, "500"),
            (
                r#"{"name":"x","seconds":{"a":"#,
                "400 请求参数类型错误:seconds",
            ),
        ] {
            assert_eq!(parse(body).map(|_| ()), Err(expected.to_owned()), "{body}");
        }
    }
}
