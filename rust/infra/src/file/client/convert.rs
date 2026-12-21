//! 存储配置字段的类型转换，对应 hutool `JSONUtil.toBean` 的 `Convert`（移植自 Go 版，用例来自 hutool 实跑）。
//!
//! - String：字符串原样；数字按 Java `Double#toString` 再经 `BigDecimal#toString`；布尔转文本；对象、数组转紧凑 JSON。
//! - Integer：数字取 int（整数低 32 位，小数向零截断）；布尔 1/0；字符串去空白后为空是 null，`0x` 按十六进制，
//!   含 e/E 报错，其余先按 `Integer#parseInt`、再按 `DecimalFormat` 取开头的数字；对象、数组报错。
//! - Boolean：数字非 0 为 true；字符串去空白、转小写后在 hutool 真值表里为 true，否则 false。
//!
//! 错误文案固定，不带原值（配置可能含凭据）。

use serde_json::Value;
use yudao_framework::{Error, Result};

fn number_format() -> Error {
    Error::internal("文件存储配置字段无法转换为数字")
}

/// `Character.isWhitespace`（MyBatis-Plus `StringUtils.isBlank` 用它判断空白）。
pub(super) fn is_java_whitespace(c: char) -> bool {
    match c {
        '\t' | '\n' | '\u{0B}' | '\u{0C}' | '\r' | '\u{1C}'..='\u{1F}' => true,
        '\u{00A0}' | '\u{2007}' | '\u{202F}' => false,
        _ => {
            // 空格类（Zs）、行分隔（Zl）、段分隔（Zp）
            matches!(
                c,
                ' ' | '\u{1680}'
                    | '\u{2000}'..='\u{200A}'
                    | '\u{2028}'
                    | '\u{2029}'
                    | '\u{205F}'
                    | '\u{3000}'
            )
        }
    }
}

/// `StringUtils.isBlank`：空或全是 Java 空白。
pub(super) fn is_blank(text: &str) -> bool {
    text.chars().all(is_java_whitespace)
}

/// hutool `CharUtil.isBlankChar`。
fn is_hutool_blank(c: char) -> bool {
    is_java_whitespace(c)
        || matches!(
            c,
            '\u{00A0}'
                | '\u{2007}'
                | '\u{202F}'
                | '\u{FEFF}'
                | '\u{202A}'
                | '\u{0}'
                | '\u{3164}'
                | '\u{2800}'
                | '\u{200C}'
                | '\u{180E}'
        )
}

fn hutool_trim(text: &str) -> &str {
    text.trim_matches(is_hutool_blank)
}

/// `Character.digit(c, 10)` 的常用子集：ASCII、全角、阿拉伯-印度数字。
fn java_digit(c: char) -> Option<u32> {
    match c {
        '0'..='9' => Some(c as u32 - '0' as u32),
        '\u{FF10}'..='\u{FF19}' => Some(c as u32 - 0xFF10),
        '\u{0660}'..='\u{0669}' => Some(c as u32 - 0x0660),
        '\u{06F0}'..='\u{06F9}' => Some(c as u32 - 0x06F0),
        _ => None,
    }
}

fn hex_digit(c: char) -> Option<u32> {
    if let Some(d) = java_digit(c) {
        return Some(d);
    }
    match c {
        'a'..='f' => Some(c as u32 - 'a' as u32 + 10),
        'A'..='F' => Some(c as u32 - 'A' as u32 + 10),
        '\u{FF41}'..='\u{FF46}' => Some(c as u32 - 0xFF41 + 10),
        '\u{FF21}'..='\u{FF26}' => Some(c as u32 - 0xFF21 + 10),
        _ => None,
    }
}

fn parse_radix(text: &str, hex: bool) -> Option<i32> {
    let mut chars = text.chars().peekable();
    let mut negative = false;
    if let Some(&c) = chars.peek()
        && (c == '+' || c == '-')
    {
        negative = c == '-';
        chars.next();
    }
    let radix: i64 = if hex { 16 } else { 10 };
    let mut value: i64 = 0;
    let mut any = false;
    for c in chars {
        let digit = if hex { hex_digit(c) } else { java_digit(c) }?;
        value = value * radix + i64::from(digit);
        if value > 1 << 31 {
            return None;
        }
        any = true;
    }
    if !any {
        return None;
    }
    if negative {
        value = -value;
    }
    i32::try_from(value).ok()
}

/// `DecimalFormat` 解析：可选 `-`，数字（可夹 `,`），可选 `.` 与小数，只取开头能解析的部分。
fn decimal_format_int(text: &str) -> Result<i32> {
    let chars: Vec<char> = text.chars().collect();
    let mut i = 0;
    let mut negative = false;
    if chars.first() == Some(&'-') {
        negative = true;
        i += 1;
    }
    let mut integer = String::new();
    let mut fraction = String::new();
    let mut digits = 0;
    while i < chars.len() {
        if chars[i] == ',' {
            i += 1;
            continue;
        }
        let Some(d) = java_digit(chars[i]) else { break };
        integer.push(char::from_digit(d, 10).unwrap_or('0'));
        digits += 1;
        i += 1;
    }
    if i < chars.len() && chars[i] == '.' {
        i += 1;
        while i < chars.len() {
            let Some(d) = java_digit(chars[i]) else { break };
            fraction.push(char::from_digit(d, 10).unwrap_or('0'));
            digits += 1;
            i += 1;
        }
    }
    if digits == 0 {
        return Err(number_format());
    }
    let whole = if integer.is_empty() { "0" } else { &integer };
    if fraction.trim_matches('0').is_empty()
        && let Ok(n) = whole.parse::<i64>()
    {
        let n = if negative { -n } else { n };
        return Ok(n as i32);
    }
    let f: f64 = format!("{whole}.{fraction}0")
        .parse()
        .map_err(|_| number_format())?;
    Ok((if negative { -f } else { f }) as i32)
}

/// Java `Double#toString`。
fn java_double_string(f: f64) -> String {
    if f.is_infinite() {
        return if f > 0.0 { "Infinity" } else { "-Infinity" }.to_owned();
    }
    if f == 0.0 {
        return "0.0".to_owned();
    }
    let sci = format!("{:e}", f.abs());
    let (mantissa, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let digits: String = mantissa.chars().filter(|c| *c != '.').collect();
    let sign = if f < 0.0 { "-" } else { "" };
    if (-3..7).contains(&exp) {
        if exp >= 0 {
            let point = exp as usize + 1;
            let mut int_part = digits.clone();
            while int_part.len() < point {
                int_part.push('0');
            }
            let frac = &int_part[point..];
            let frac = if frac.is_empty() { "0" } else { frac };
            format!("{sign}{}.{frac}", &int_part[..point])
        } else {
            format!("{sign}0.{}{digits}", "0".repeat((-exp - 1) as usize))
        }
    } else {
        let rest = if digits.len() > 1 { &digits[1..] } else { "0" };
        format!("{sign}{}.{rest}E{exp}", &digits[..1])
    }
}

/// Java `new BigDecimal(text).toString()`，`text` 是 `Double#toString` 的输出。
fn big_decimal_string(text: &str) -> String {
    let (sign, text) = match text.strip_prefix('-') {
        Some(rest) => ("-", rest),
        None => ("", text),
    };
    let (mantissa, exp_text) = text.split_once('E').unwrap_or((text, ""));
    let exponent: i64 = exp_text.parse().unwrap_or(0);
    let (whole, fraction) = mantissa.split_once('.').unwrap_or((mantissa, ""));
    let mut digits = format!("{whole}{fraction}").trim_start_matches('0').to_owned();
    if digits.is_empty() {
        digits = "0".to_owned();
    }
    let scale = fraction.len() as i64 - exponent;
    let adjusted = digits.len() as i64 - 1 - scale;
    if scale >= 0 && adjusted >= -6 {
        if scale == 0 {
            return format!("{sign}{digits}");
        }
        let scale = scale as usize;
        if digits.len() <= scale {
            digits = format!("{}{digits}", "0".repeat(scale - digits.len() + 1));
        }
        let split = digits.len() - scale;
        return format!("{sign}{}.{}", &digits[..split], &digits[split..]);
    }
    let mut result = digits[..1].to_owned();
    if digits.len() > 1 {
        result.push('.');
        result.push_str(&digits[1..]);
    }
    if adjusted >= 0 {
        format!("{sign}{result}E+{adjusted}")
    } else {
        format!("{sign}{result}E{adjusted}")
    }
}

/// 转 String 字段；`null` 为 `None`。
pub(super) fn to_string(value: &Value) -> Result<Option<String>> {
    Ok(Some(match value {
        Value::Null => return Ok(None),
        Value::String(text) => text.clone(),
        Value::Bool(flag) => flag.to_string(),
        Value::Number(number) => {
            if let Some(n) = number.as_i64() {
                n.to_string()
            } else if let Some(n) = number.as_u64() {
                n.to_string()
            } else {
                let f = number.as_f64().ok_or_else(number_format)?;
                if f.is_infinite() {
                    java_double_string(f)
                } else if f == 0.0 {
                    "0.0".to_owned()
                } else {
                    big_decimal_string(&java_double_string(f))
                }
            }
        }
        other => serde_json::to_string(other).map_err(Error::internal)?,
    }))
}

/// 转 Integer 字段；`null` 与空白字符串为 `None`。
pub(super) fn to_int(value: &Value) -> Result<Option<i32>> {
    match value {
        Value::Null => Ok(None),
        Value::Bool(flag) => Ok(Some(i32::from(*flag))),
        Value::Number(number) => {
            if let Some(n) = number.as_i64() {
                Ok(Some(n as i32))
            } else if let Some(n) = number.as_u64() {
                Ok(Some(n as i32))
            } else {
                Ok(Some(number.as_f64().ok_or_else(number_format)? as i32))
            }
        }
        Value::String(text) => {
            let text = hutool_trim(text);
            if text.is_empty() {
                return Ok(None);
            }
            let mut head = text.chars();
            if let (Some('0'), Some('x' | 'X')) = (head.next(), head.next()) {
                let rest: String = text.chars().skip(2).collect();
                return parse_radix(&rest, true)
                    .map(Some)
                    .ok_or_else(number_format);
            }
            if text.contains(['e', 'E']) {
                return Err(number_format());
            }
            if let Some(n) = parse_radix(text, false) {
                return Ok(Some(n));
            }
            decimal_format_int(text).map(Some)
        }
        _ => Err(number_format()),
    }
}

/// 转 Boolean 字段；`null` 为 `None`。
pub(super) fn to_bool(value: &Value) -> Option<bool> {
    Some(match value {
        Value::Null => return None,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64().is_some_and(|f| f != 0.0),
        Value::String(text) => matches!(
            hutool_trim(text).to_lowercase().as_str(),
            "true" | "yes" | "y" | "t" | "ok" | "1" | "on" | "是" | "对" | "真" | "對" | "√"
        ),
        _ => false,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn string_conversion() {
        assert_eq!(to_string(&json!(100.0)).unwrap().unwrap(), "100.0");
        assert_eq!(to_string(&json!(1e7)).unwrap().unwrap(), "1.0E+7");
        assert_eq!(to_string(&json!(0.0001)).unwrap().unwrap(), "0.00010");
        assert_eq!(to_string(&json!(12)).unwrap().unwrap(), "12");
        assert_eq!(to_string(&json!(true)).unwrap().unwrap(), "true");
        assert_eq!(to_string(&json!({"a": 1})).unwrap().unwrap(), r#"{"a":1}"#);
    }

    #[test]
    fn int_conversion() {
        assert_eq!(to_int(&json!("21")).unwrap(), Some(21));
        assert_eq!(to_int(&json!(" ")).unwrap(), None);
        assert_eq!(to_int(&json!("0x10")).unwrap(), Some(16));
        assert_eq!(to_int(&json!("12abc")).unwrap(), Some(12));
        assert!(to_int(&json!("1e3")).is_err());
        assert!(to_int(&json!("abc")).is_err());
        assert!(to_int(&json!([1])).is_err());
        assert_eq!(to_int(&json!(true)).unwrap(), Some(1));
        assert_eq!(to_int(&json!(21.9)).unwrap(), Some(21));
    }

    #[test]
    fn bool_conversion() {
        assert_eq!(to_bool(&json!("YES")), Some(true));
        assert_eq!(to_bool(&json!("no")), Some(false));
        assert_eq!(to_bool(&json!(2)), Some(true));
        assert_eq!(to_bool(&Value::Null), None);
    }

    #[test]
    fn blank() {
        assert!(is_blank(" \t\n"));
        assert!(!is_blank("\u{00A0}"));
        assert!(!is_blank("a"));
    }
}
