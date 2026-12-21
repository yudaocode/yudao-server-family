//! 站内信的参数：请求里的 `templateParams`（Java `Map<String, Object>`）与模板的 `params` 列（`List<String>`）。
//!
//! Jackson 把 `Map<String, Object>` 读成 `LinkedHashMap`：保持键第一次出现的位置，重复的键取最后的值；整数是
//! `Integer`、`Long` 或 `BigInteger`，带小数点或指数的是 `Double`，对象与数组按同样的规则嵌套。写出时 `Long`
//! 超出 JS 安全整数的写成字符串（`NumberSerializer`，边界值本身也写成字符串），`Double` 取 `Double#toString`。
//! `serde_json::Map` 按键排序，数字也不区分整数与小数，这里单独表示。

use std::fmt::{self, Write as _};

use serde::de::{self, Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use serde_json::value::RawValue;
use yudao_framework::{Error, Result};

/// `NumberSerializer` 的安全整数边界。
const MAX_SAFE_INTEGER: i128 = 9_007_199_254_740_991;

/// `web::json::jackson` 里「InvalidFormatException，值为空」的错误标记（该模块不对外开放）。
const INVALID_FORMAT_EMPTY: &str = "\u{0}jackson:invalid-format:";

/// Jackson 读出的一个值。
#[derive(Debug, Clone, PartialEq)]
pub(crate) enum Param {
    Null,
    Bool(bool),
    /// `Integer`、`Long`、`BigInteger`。
    Integer(i128),
    Double(f64),
    Text(String),
    List(Vec<Param>),
    Map(Vec<(String, Param)>),
}

impl Param {
    /// Java `Object#toString`：`Map` 为 `{k=v, ...}`，`List` 为 `[a, b]`，字符串不加引号。
    pub(crate) fn java_string(&self) -> String {
        match self {
            Self::Null => "null".to_owned(),
            Self::Bool(flag) => flag.to_string(),
            Self::Integer(number) => number.to_string(),
            Self::Double(number) => java_double(*number),
            Self::Text(text) => text.clone(),
            Self::List(items) => format!(
                "[{}]",
                items
                    .iter()
                    .map(Self::java_string)
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
            Self::Map(entries) => format!(
                "{{{}}}",
                entries
                    .iter()
                    .map(|(key, value)| format!("{key}={}", value.java_string()))
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
        }
    }

    /// Jackson 写出的紧凑 JSON（`Long` 超出安全整数的写成字符串）。
    pub(crate) fn to_json(&self) -> String {
        let mut out = String::new();
        self.write_json(&mut out);
        out
    }

    fn write_json(&self, out: &mut String) {
        match self {
            Self::Null => out.push_str("null"),
            Self::Bool(flag) => out.push_str(if *flag { "true" } else { "false" }),
            Self::Integer(number) => {
                let is_long = i32::try_from(*number).is_err() && i64::try_from(*number).is_ok();
                if is_long && !(-MAX_SAFE_INTEGER < *number && *number < MAX_SAFE_INTEGER) {
                    let _ = write!(out, "\"{number}\"");
                } else {
                    let _ = write!(out, "{number}");
                }
            }
            Self::Double(number) => out.push_str(&java_double(*number)),
            Self::Text(text) => write_json_string(out, text),
            Self::List(items) => {
                out.push('[');
                for (index, item) in items.iter().enumerate() {
                    if index > 0 {
                        out.push(',');
                    }
                    item.write_json(out);
                }
                out.push(']');
            }
            Self::Map(entries) => write_json_map(out, entries),
        }
    }
}

fn write_json_map(out: &mut String, entries: &[(String, Param)]) {
    out.push('{');
    for (index, (key, value)) in entries.iter().enumerate() {
        if index > 0 {
            out.push(',');
        }
        write_json_string(out, key);
        out.push(':');
        value.write_json(out);
    }
    out.push('}');
}

/// Jackson 的字符串转义：`"`、`\`、`\b\f\n\r\t`，其余控制字符 `\u00XX`（大写十六进制）。
fn write_json_string(out: &mut String, text: &str) {
    out.push('"');
    for c in text.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c < ' ' => {
                let _ = write!(out, "\\u{:04X}", u32::from(c));
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

/// Java `Double#toString`：绝对值在 [1e-3, 1e7) 内写十进制（至少一位小数），否则写 `d.dddE±n`。
fn java_double(value: f64) -> String {
    if value == 0.0 {
        return if value.is_sign_negative() {
            "-0.0".to_owned()
        } else {
            "0.0".to_owned()
        };
    }
    let scientific = format!("{:e}", value.abs());
    let (mantissa, exponent) = scientific.split_once('e').unwrap_or((&scientific, "0"));
    let exponent: i32 = exponent.parse().unwrap_or(0);
    let digits: String = mantissa.chars().filter(|c| *c != '.').collect();
    let sign = if value < 0.0 { "-" } else { "" };
    if !(-3..7).contains(&exponent) {
        let fraction = digits
            .get(1..)
            .filter(|rest| !rest.is_empty())
            .unwrap_or("0");
        return format!("{sign}{}.{fraction}E{exponent}", &digits[..1]);
    }
    if exponent < 0 {
        return format!("{sign}0.{}{digits}", "0".repeat((-exponent - 1) as usize));
    }
    let integer_len = exponent as usize + 1;
    if digits.len() > integer_len {
        format!(
            "{sign}{}.{}",
            &digits[..integer_len],
            &digits[integer_len..]
        )
    } else {
        format!("{sign}{digits}{}.0", "0".repeat(integer_len - digits.len()))
    }
}

struct ParamVisitor;

impl<'de> Visitor<'de> for ParamVisitor {
    type Value = Param;

    fn expecting(&self, formatter: &mut fmt::Formatter) -> fmt::Result {
        formatter.write_str("任意 JSON 值")
    }

    fn visit_unit<E: de::Error>(self) -> std::result::Result<Param, E> {
        Ok(Param::Null)
    }

    fn visit_none<E: de::Error>(self) -> std::result::Result<Param, E> {
        Ok(Param::Null)
    }

    fn visit_bool<E: de::Error>(self, value: bool) -> std::result::Result<Param, E> {
        Ok(Param::Bool(value))
    }

    fn visit_i64<E: de::Error>(self, value: i64) -> std::result::Result<Param, E> {
        Ok(Param::Integer(value.into()))
    }

    fn visit_u64<E: de::Error>(self, value: u64) -> std::result::Result<Param, E> {
        Ok(Param::Integer(value.into()))
    }

    fn visit_f64<E: de::Error>(self, value: f64) -> std::result::Result<Param, E> {
        Ok(Param::Double(value))
    }

    fn visit_str<E: de::Error>(self, value: &str) -> std::result::Result<Param, E> {
        Ok(Param::Text(value.to_owned()))
    }

    fn visit_string<E: de::Error>(self, value: String) -> std::result::Result<Param, E> {
        Ok(Param::Text(value))
    }

    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> std::result::Result<Param, A::Error> {
        let mut items = Vec::new();
        while let Some(item) = seq.next_element::<Param>()? {
            items.push(item);
        }
        Ok(Param::List(items))
    }

    fn visit_map<A: MapAccess<'de>>(self, map: A) -> std::result::Result<Param, A::Error> {
        Ok(Param::Map(read_entries(map)?.0))
    }
}

impl<'de> Deserialize<'de> for Param {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> std::result::Result<Self, D::Error> {
        deserializer.deserialize_any(ParamVisitor)
    }
}

/// `LinkedHashMap#put`：重复的键保留第一次的位置、换成最后的值。
fn read_entries<'de, A: MapAccess<'de>>(mut map: A) -> std::result::Result<ParamMap, A::Error> {
    let mut entries: Vec<(String, Param)> = Vec::new();
    while let Some((key, value)) = map.next_entry::<String, Param>()? {
        match entries.iter_mut().find(|(existing, _)| *existing == key) {
            Some(slot) => slot.1 = value,
            None => entries.push((key, value)),
        }
    }
    Ok(ParamMap(entries))
}

/// 请求里的 `templateParams`，保持 Jackson `LinkedHashMap` 的顺序与数字类型。
#[derive(Debug, Clone, Default, PartialEq)]
pub(crate) struct ParamMap(Vec<(String, Param)>);

impl ParamMap {
    pub(crate) fn get(&self, key: &str) -> Option<&Param> {
        self.0
            .iter()
            .find(|(existing, _)| existing == key)
            .map(|(_, value)| value)
    }

    /// `JsonUtils.toJsonString`：存进 `template_params` 列的文本。
    pub(crate) fn to_json(&self) -> String {
        let mut out = String::new();
        write_json_map(&mut out, &self.0);
        out
    }

    /// Hutool `StrUtil.format(content, map)`：按顺序逐个把 `{key}` 替换成值的 `toString`，值为 null 的跳过。
    pub(crate) fn format_content(&self, content: &str) -> String {
        let mut result = content.to_owned();
        for (key, value) in &self.0 {
            if matches!(value, Param::Null) {
                continue;
            }
            result = result.replace(&format!("{{{key}}}"), &value.java_string());
        }
        result
    }
}

/// `templateParams` 字段：缺省与 `null` 都是没有（Java 的 `null` 引用）；空白串是 `InvalidFormatException`（值为空），
/// 其它字符串、数组与标量是类型错误（字段路径）。没有用 `Option`：绑定器对 `Option` 字段把 `""` 当成 null，比 Java 宽松。
#[derive(Debug, Default)]
pub(crate) struct TemplateParams(pub(crate) Option<ParamMap>);

struct TemplateParamsVisitor;

impl<'de> Visitor<'de> for TemplateParamsVisitor {
    type Value = TemplateParams;

    fn expecting(&self, formatter: &mut fmt::Formatter) -> fmt::Result {
        formatter.write_str("对象或 null")
    }

    fn visit_unit<E: de::Error>(self) -> std::result::Result<TemplateParams, E> {
        Ok(TemplateParams(None))
    }

    fn visit_none<E: de::Error>(self) -> std::result::Result<TemplateParams, E> {
        Ok(TemplateParams(None))
    }

    fn visit_str<E: de::Error>(self, value: &str) -> std::result::Result<TemplateParams, E> {
        if value.trim_matches(|c: char| c <= ' ').is_empty() {
            Err(E::custom(INVALID_FORMAT_EMPTY))
        } else {
            Err(E::invalid_type(de::Unexpected::Str(value), &self))
        }
    }

    fn visit_map<A: MapAccess<'de>>(self, map: A) -> std::result::Result<TemplateParams, A::Error> {
        Ok(TemplateParams(Some(read_entries(map)?)))
    }
}

impl<'de> Deserialize<'de> for TemplateParams {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> std::result::Result<Self, D::Error> {
        deserializer.deserialize_any(TemplateParamsVisitor)
    }
}

/// Java `Character.isWhitespace`：Zs、Zl、Zp 中除不换行空格（U+00A0、U+2007、U+202F）外的字符，加 U+0009–U+000D、U+001C–U+001F。
fn is_java_whitespace(c: char) -> bool {
    matches!(
        c,
        '\t'..='\r'
            | '\u{1c}'..='\u{1f}'
            | ' '
            | '\u{1680}'
            | '\u{2000}'..='\u{2006}'
            | '\u{2008}'..='\u{200a}'
            | '\u{2028}'
            | '\u{2029}'
            | '\u{205f}'
            | '\u{3000}'
    )
}

/// 模板 `params` 列的取值，Jackson `List<String>`（`JacksonTypeHandler`）：
/// - 空白（`Character.isWhitespace`）读成 null；
/// - 只读第一个根值，其后的内容忽略（`JsonUtils` 的 `ObjectMapper` 不开 `FAIL_ON_TRAILING_TOKENS`）；
/// - 成员为数字时取原文、布尔转成文本、null 保留，对象与数组读取失败；
/// - 读取失败是系统异常（MyBatis 在读行时抛出，所有读到该行的接口都失败）。
pub(crate) fn decode_params_column(raw: Option<&str>) -> Result<Option<Vec<Option<String>>>> {
    let Some(raw) = raw else {
        return Ok(None);
    };
    if raw.chars().all(is_java_whitespace) {
        return Ok(None);
    }
    let mut stream =
        serde_json::Deserializer::from_str(raw).into_iter::<Option<Vec<Box<RawValue>>>>();
    let Some(first) = stream.next() else {
        return Ok(None);
    };
    let Some(items) = first.map_err(Error::internal)? else {
        return Ok(None);
    };
    items
        .iter()
        .map(|item| {
            let text = item.get().trim();
            match text.as_bytes().first() {
                Some(b'"') => serde_json::from_str::<String>(text)
                    .map(Some)
                    .map_err(Error::internal),
                Some(b'n') => Ok(None),
                Some(b'{' | b'[') => Err(Error::internal(
                    "模板参数列表的成员不是字符串、数字、布尔或 null",
                )),
                _ => Ok(Some(text.to_owned())),
            }
        })
        .collect::<Result<Vec<_>>>()
        .map(Some)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse(body: &str) -> ParamMap {
        #[derive(serde::Deserialize)]
        struct Body {
            #[serde(default)]
            params: TemplateParams,
        }
        serde_json::from_str::<Body>(body)
            .expect("合法 JSON")
            .params
            .0
            .expect("有参数")
    }

    #[test]
    fn keeps_order_number_kinds_and_last_duplicate() {
        let params = parse(
            r#"{"params": {"b": 1.0, "2": "x", "1": 1E2, "a": 0, "b": 7,
            "big": 9007199254740993, "safe": 9007199254740990, "d": {"y": [1, "x", null], "x": 1e2}}}"#,
        );
        assert_eq!(
            params.to_json(),
            r#"{"b":7,"2":"x","1":100.0,"a":0,"big":"9007199254740993","safe":9007199254740990,"d":{"y":[1,"x",null],"x":100.0}}"#
        );
        assert_eq!(
            params.get("d").map(Param::java_string).as_deref(),
            Some("{y=[1, x, null], x=100.0}")
        );
        assert_eq!(
            params.format_content("{b}{2}{1}{a}{missing}"),
            "7x100.00{missing}"
        );
    }

    #[test]
    fn java_double_text() {
        for (value, text) in [
            (1.5, "1.5"),
            (100.0, "100.0"),
            (0.001, "0.001"),
            (0.000_123, "1.23E-4"),
            (9_999_999.0, "9999999.0"),
            (1.0e7, "1.0E7"),
            (1.234e10, "1.234E10"),
            (-2.5e-5, "-2.5E-5"),
            (-0.0, "-0.0"),
            (123_456.789, "123456.789"),
        ] {
            assert_eq!(java_double(value), text, "{value}");
        }
    }

    #[test]
    fn string_escapes_follow_jackson() {
        let mut out = String::new();
        write_json_string(&mut out, "a\"b\\c\n\u{1}\u{1f}/é");
        assert_eq!(out, "\"a\\\"b\\\\c\\n\\u0001\\u001F/é\"");
    }

    #[test]
    fn params_column_decoding() {
        let decode = |raw| decode_params_column(Some(raw));
        let text = |items: &[Option<&str>]| {
            Some(items.iter().map(|item| item.map(str::to_owned)).collect())
        };
        assert_eq!(
            decode("[1,true,null]").unwrap(),
            text(&[Some("1"), Some("true"), None])
        );
        assert_eq!(
            decode("[1.0, \"a\"] ignored [\"b\"]").unwrap(),
            text(&[Some("1.0"), Some("a")])
        );
        assert_eq!(decode(" \u{1c}").unwrap(), None);
        assert_eq!(decode("null").unwrap(), None);
        assert!(decode("[{}]").is_err());
        assert!(decode("{}").is_err());
        assert!(decode("[1,").is_err());
    }
}
