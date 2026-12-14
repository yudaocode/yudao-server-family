//! 按 Jackson 2.21.4 默认配置（Spring Boot 3.5 的 `ObjectMapper`）绑定单个请求体字段，供需要与 Java 逐值对齐的
//! DTO 字段用 `#[serde(default, deserialize_with = "…")]` 选用。其余字段由 [`super::parse_json_body`] 的通用绑定
//! （`web::json_bind`）按目标类型转换，整数规则与这里的 [`whole_number`] 相同。
//!
//! 字段按原始 JSON 文本（`RawValue`）判定，数字保留词法类型：整数字面量按整数范围判断（Jackson 读成
//! `BIG_INTEGER` 的一律越界），带小数点或指数的按浮点转换后截断；列表成员里的数字保留原文（Jackson
//! `getText`）。通用绑定把这些字段所在值的请求体原文交给它们，重复的键逐次交一遍。
//!
//! 失败经 [`super::parse_json_body`] 按 Java `GlobalExceptionHandler` 映射：
//! - `InvalidFormatException`：`请求参数类型错误:{值}`（值为去掉首尾空白后的原文，集合收到空白串时为空）；
//! - `MismatchedInputException`：`请求参数类型错误:{字段路径}`；
//! - 数值超出 Java 类型范围（`InputCoercionException` 被包成普通 `JsonMappingException`）、字符串转数字时长度
//!   超过 1000（`StreamReadConstraints`）：系统异常。

use std::borrow::Cow;

use serde::Deserialize;
use serde::de::{Deserializer, Error};
use serde_json::value::RawValue;

const INVALID_FORMAT: &str = "\u{0}jackson:invalid-format:";
const MISMATCHED_INPUT: &str = "\u{0}jackson:mismatched-input:";
const INPUT_COERCION: &str = "\u{0}jackson:input-coercion";
const NUMBER_LENGTH: &str = "\u{0}jackson:number-length";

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

/// [`super::parse_json_body`] 识别的失败种类。
pub(super) enum Failure<'a> {
    /// 值的原文。
    InvalidFormat(&'a str),
    /// 追加在字段路径后的下标，如 `[0]`。
    MismatchedInput(&'a str),
    InputCoercion,
    NumberLength,
}

pub(super) fn classify(message: &str) -> Option<Failure<'_>> {
    if let Some(value) = message.strip_prefix(INVALID_FORMAT) {
        Some(Failure::InvalidFormat(value))
    } else if let Some(suffix) = message.strip_prefix(MISMATCHED_INPUT) {
        Some(Failure::MismatchedInput(suffix))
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

#[cfg(test)]
mod tests {
    use serde::Deserialize;

    use crate::error::Error;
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

    /// 值开始后才出现语法错误：期望值取自 `fixtures/jackson-binding.java.out` 的 `broken-*`（同类型的 `Integer`、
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
