//! 按 Jackson 2.21.4 默认配置（Spring Boot 3.5 的 `ObjectMapper`）绑定单个请求体字段，供需要与 Java 逐值对齐的
//! DTO 字段用 `#[serde(default, deserialize_with = "…")]` 选用。未选用的字段仍走 [`super::parse_json_body`] 的通用回退。
//!
//! 失败经 [`super::parse_json_body`] 按 Java `GlobalExceptionHandler` 映射：
//! - `InvalidFormatException`：`请求参数类型错误:{值}`（值为去掉首尾空白后的原文，集合收到空白串时为空）；
//! - `MismatchedInputException`：`请求参数类型错误:{字段路径}`；
//! - 数值超出 Java 类型范围（`InputCoercionException` 被包成普通 `JsonMappingException`）：系统异常。

use serde::Deserialize;
use serde::de::{Deserializer, Error};
use serde_json::Value;

const INVALID_FORMAT: &str = "\u{0}jackson:invalid-format:";
const MISMATCHED_INPUT: &str = "\u{0}jackson:mismatched-input:";
const INPUT_COERCION: &str = "\u{0}jackson:input-coercion";

/// [`super::parse_json_body`] 识别的失败种类。
pub(super) enum Failure<'a> {
    /// 值的原文。
    InvalidFormat(&'a str),
    /// 追加在字段路径后的下标，如 `[0]`。
    MismatchedInput(&'a str),
    InputCoercion,
}

pub(super) fn classify(message: &str) -> Option<Failure<'_>> {
    if let Some(value) = message.strip_prefix(INVALID_FORMAT) {
        Some(Failure::InvalidFormat(value))
    } else if let Some(suffix) = message.strip_prefix(MISMATCHED_INPUT) {
        Some(Failure::MismatchedInput(suffix))
    } else if message.starts_with(INPUT_COERCION) {
        Some(Failure::InputCoercion)
    } else {
        None
    }
}

fn invalid_format<E: Error>(value: &str) -> E {
    E::custom(format_args!("{INVALID_FORMAT}{value}"))
}

fn mismatched_input<E: Error>(suffix: &str) -> E {
    E::custom(format_args!("{MISMATCHED_INPUT}{suffix}"))
}

fn input_coercion<E: Error>() -> E {
    E::custom(INPUT_COERCION)
}

/// Java `String.trim`：去掉首尾不大于 U+0020 的字符（Jackson 的空白判断同此）。
fn java_trim(text: &str) -> &str {
    text.trim_matches(|c: char| c <= ' ')
}

/// `Integer`：整数照收（越界为系统异常）；小数按 `ACCEPT_FLOAT_AS_INT` 向零截断（`1800.5` 得 1800，超出
/// `int` 范围为系统异常）；字符串去首尾空白后为空得 null，否则按十进制整数解析（允许 `+`），不是整数
/// （`"1800.0"`、`"1e3"`）或越界为 `InvalidFormatException`；布尔、数组、对象为 `MismatchedInputException`。
pub fn integer<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Option<i32>, D::Error> {
    whole_number(
        Value::deserialize(deserializer)?,
        f64::from(i32::MIN),
        f64::from(i32::MAX),
        // 范围已校验，`as` 只做向零截断
        |value| value as i32,
    )
}

/// `Long`：规则同 [`integer`]，范围为 `long`。
pub fn long<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Option<i64>, D::Error> {
    whole_number(
        Value::deserialize(deserializer)?,
        i64::MIN as f64,
        i64::MAX as f64,
        |value| value as i64,
    )
}

fn whole_number<T, E>(
    value: Value,
    min: f64,
    max: f64,
    truncate: fn(f64) -> T,
) -> Result<Option<T>, E>
where
    T: TryFrom<i64> + std::str::FromStr,
    E: Error,
{
    match value {
        Value::Null => Ok(None),
        Value::Number(number) => {
            if let Some(integer) = number.as_i64() {
                return T::try_from(integer).map(Some).map_err(|_| input_coercion());
            }
            if number.is_u64() {
                // 大于 `i64::MAX` 的整数对 `int`、`long` 都越界
                return Err(input_coercion());
            }
            let float = number.as_f64().unwrap_or(f64::NAN);
            // Jackson：`d < MIN || d > MAX` 报越界，边界值本身可以
            if !(min..=max).contains(&float) {
                return Err(input_coercion());
            }
            Ok(Some(truncate(float)))
        }
        Value::String(text) => {
            let text = java_trim(&text);
            if text.is_empty() {
                return Ok(None);
            }
            text.parse::<T>()
                .map(Some)
                .map_err(|_| invalid_format(text))
        }
        Value::Bool(_) | Value::Array(_) | Value::Object(_) => Err(mismatched_input("")),
    }
}

/// `List<String>`：数组成员为字符串照收、null 保留、数字和布尔转成文本（数字按 `serde_json` 规范化，如 `1e3`
/// 得 `"1000.0"`，Jackson 保留原文），成员为数组、对象时为 `MismatchedInputException`（路径带下标）；整个值为
/// 空白字符串时为 `InvalidFormatException`（值为空），其它字符串、数字、布尔、对象为 `MismatchedInputException`
/// （`ACCEPT_SINGLE_VALUE_AS_ARRAY` 默认关闭）。
pub fn string_list<'de, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<Option<Vec<Option<String>>>, D::Error> {
    match Value::deserialize(deserializer)? {
        Value::Null => Ok(None),
        Value::Array(items) => items
            .into_iter()
            .enumerate()
            .map(|(index, item)| match item {
                Value::Null => Ok(None),
                Value::String(text) => Ok(Some(text)),
                Value::Number(number) => Ok(Some(number.to_string())),
                Value::Bool(flag) => Ok(Some(flag.to_string())),
                Value::Array(_) | Value::Object(_) => Err(mismatched_input(&format!("[{index}]"))),
            })
            .collect::<Result<Vec<_>, _>>()
            .map(Some),
        Value::String(text) if java_trim(&text).is_empty() => Err(invalid_format("")),
        _ => Err(mismatched_input("")),
    }
}

#[cfg(test)]
mod tests {
    use serde::Deserialize;

    use crate::error::Error;
    use crate::web::parse_json_body;

    /// 字段类型对照 Java `OAuth2ClientSaveReqVO`；期望值来自 Jackson 2.21.4 的实测（JDK 17、默认 `ObjectMapper`
    /// 关闭 `FAIL_ON_UNKNOWN_PROPERTIES`）。
    #[derive(Debug, Deserialize, PartialEq)]
    #[serde(rename_all = "camelCase")]
    struct Form {
        #[serde(default, deserialize_with = "super::long")]
        id: Option<i64>,
        #[serde(default, deserialize_with = "super::integer")]
        seconds: Option<i32>,
        #[serde(default, deserialize_with = "super::string_list")]
        uris: Option<Vec<Option<String>>>,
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
            ("\"05\"", Some(5)),
            ("\"\"", None),
            ("\"  \"", None),
            ("\"\\t\"", None),
            ("null", None),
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
            ("\"abc\"", "400 请求参数类型错误:abc"),
            ("\"-\"", "400 请求参数类型错误:-"),
            ("\"\u{3000}\"", "400 请求参数类型错误:\u{3000}"),
            ("true", "400 请求参数类型错误:seconds"),
            ("[1]", "400 请求参数类型错误:seconds"),
            ("{}", "400 请求参数类型错误:seconds"),
            ("2147483648", "500"),
            ("2147483647.9", "500"),
            ("-2147483648.5", "500"),
            ("1e20", "500"),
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
        assert_eq!(id("1.0"), Ok(Some(1)));
        assert_eq!(id("1.5"), Ok(Some(1)));
        assert_eq!(id("\" 7 \""), Ok(Some(7)));
        assert_eq!(id("\"\""), Ok(None));
        assert_eq!(id("9223372036854775807.0"), Ok(Some(i64::MAX)));
        assert_eq!(id("\"1.0\""), Err("400 请求参数类型错误:1.0".to_owned()));
        assert_eq!(
            id("\"9223372036854775808\""),
            Err("400 请求参数类型错误:9223372036854775808".to_owned())
        );
        assert_eq!(id("true"), Err("400 请求参数类型错误:id".to_owned()));
        assert_eq!(id("9223372036854775808"), Err("500".to_owned()));
        assert_eq!(id("1e19"), Err("500".to_owned()));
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
}
