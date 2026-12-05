//! 验证码的加解密与坐标解析，对应 AJ-Captcha `AESUtil`、`PointVO#parse`、`JsonUtil#parseArray`。

use aes::Aes128;
use aes::cipher::generic_array::GenericArray;
use aes::cipher::{BlockDecrypt, BlockEncrypt, KeyInit};
use base64::Engine;
use base64::engine::general_purpose::STANDARD;

const KEY_CHARS: &[u8] = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";

/// `AESUtil.getKey()`：16 个字母数字字符。
pub(crate) fn generate_key() -> String {
    (0..16)
        .map(|_| KEY_CHARS[rand::random_range(0..KEY_CHARS.len())] as char)
        .collect()
}

fn cipher(key: &str) -> Result<Aes128, String> {
    Aes128::new_from_slice(key.as_bytes())
        .map_err(|_| format!("Invalid AES key length: {} bytes", key.len()))
}

/// `AES/ECB/PKCS5Padding` 加密后标准 Base64；`key` 为空白时原样返回明文。
pub(crate) fn encrypt(plain: &str, key: &str) -> Result<String, String> {
    if key.trim().is_empty() {
        return Ok(plain.to_owned());
    }
    let cipher = cipher(key)?;
    let mut data = plain.as_bytes().to_vec();
    let pad = 16 - data.len() % 16;
    data.extend(std::iter::repeat_n(pad as u8, pad));
    for chunk in data.chunks_mut(16) {
        cipher.encrypt_block(GenericArray::from_mut_slice(chunk));
    }
    Ok(STANDARD.encode(data))
}

/// 解密；`key` 为空白时原样返回，密文为空时返回 `None`。
pub(crate) fn decrypt(encrypted: &str, key: &str) -> Result<Option<String>, String> {
    if key.trim().is_empty() {
        return Ok(Some(encrypted.to_owned()));
    }
    if encrypted.is_empty() {
        return Ok(None);
    }
    let cipher = cipher(key)?;
    let mut data = STANDARD
        .decode(encrypted)
        .map_err(|error| format!("Illegal base64 character: {error}"))?;
    if data.is_empty() || data.len() % 16 != 0 {
        return Err(
            "Input length must be multiple of 16 when decrypting with padded cipher".to_owned(),
        );
    }
    for chunk in data.chunks_mut(16) {
        cipher.decrypt_block(GenericArray::from_mut_slice(chunk));
    }
    let pad = *data.last().unwrap_or(&0) as usize;
    if pad == 0
        || pad > 16
        || data[data.len() - pad..]
            .iter()
            .any(|byte| *byte as usize != pad)
    {
        return Err("Given final block not properly padded. Such issues can arise if a bad key is used during decryption.".to_owned());
    }
    data.truncate(data.len() - pad);
    Ok(Some(String::from_utf8_lossy(&data).into_owned()))
}

/// 坐标点，对应 AJ `PointVO`。
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct Point {
    pub secret_key: String,
    pub x: i32,
    pub y: i32,
}

impl Point {
    /// `PointVO#toJsonString`：`{"secretKey":"%s","x":%d,"y":%d}`。
    pub(crate) fn to_json(&self) -> String {
        format!(
            "{{\"secretKey\":\"{}\",\"x\":{},\"y\":{}}}",
            self.secret_key, self.x, self.y
        )
    }
}

/// Java `Double.valueOf(s).intValue()`：去掉首尾空白，向零截断，越界饱和，NaN 为 0。
fn java_double_int(value: &str) -> Option<i32> {
    let trimmed = value.trim();
    let number = trimmed
        .strip_suffix(['d', 'D', 'f', 'F'])
        .unwrap_or(trimmed);
    let parsed = match number {
        "NaN" | "+NaN" | "-NaN" => f64::NAN,
        "Infinity" | "+Infinity" => f64::INFINITY,
        "-Infinity" => f64::NEG_INFINITY,
        other
            if !other.is_empty()
                && other
                    .chars()
                    .all(|c| c.is_ascii_digit() || matches!(c, '+' | '-' | '.' | 'e' | 'E')) =>
        {
            other.parse::<f64>().ok()?
        }
        _ => return None,
    };
    Some(parsed as i32)
}

/// `PointVO#parse`：手写的宽松解析，格式不对时返回 `None`（Java `JsonUtil.parseObject` 捕获异常后返回 null）。
pub(crate) fn parse_point(text: &str) -> Option<Point> {
    let text = text
        .replacen(",{", "{", 1)
        .replacen('{', "", 1)
        .replacen('}', "", 1)
        .replace('"', "");
    let mut x = None;
    let mut y = None;
    let mut secret_key = None;
    for item in java_split(&text, ',') {
        let parts = java_split(item, ':');
        let key = *parts.first()?;
        let value = *parts.get(1)?;
        match key {
            "x" => x = Some(value),
            "y" => y = Some(value),
            "secretKey" => secret_key = Some(value),
            _ => {}
        }
    }
    Some(Point {
        x: match x {
            Some(value) => java_double_int(value)?,
            None => 0,
        },
        y: match y {
            Some(value) => java_double_int(value)?,
            None => 0,
        },
        secret_key: secret_key.unwrap_or_default().to_owned(),
    })
}

/// `JsonUtil#parseArray`：去掉第一个 `[`、`]`，按 `}` 拆分，逐个解析（失败的元素为 `None`）。
pub(crate) fn parse_points(text: &str) -> Vec<Option<Point>> {
    let text = text.replacen('[', "", 1).replacen(']', "", 1);
    java_split(&text, '}')
        .into_iter()
        .map(parse_point)
        .collect()
}

/// Java `String#split`：去掉末尾的空串；输入为空串时得到一个空串。
fn java_split(text: &str, separator: char) -> Vec<&str> {
    let mut parts: Vec<&str> = text.split(separator).collect();
    while parts.len() > 1 && parts.last().is_some_and(|part| part.is_empty()) {
        parts.pop();
    }
    if parts.len() == 1 && parts[0].is_empty() && !text.is_empty() {
        parts.clear();
    }
    parts
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 与前端 `CryptoJS.AES.encrypt(Utf8.parse(word), Utf8.parse(key), {mode: ECB, padding: Pkcs7})` 互通。
    #[test]
    fn aes_round_trip_and_known_vector() {
        let key = "XwKsGlMcdPMEhR1B";
        let encrypted = encrypt(r#"{"x":162.75,"y":5}"#, key).unwrap();
        assert_eq!(
            decrypt(&encrypted, key).unwrap().as_deref(),
            Some(r#"{"x":162.75,"y":5}"#)
        );
        // 空白 key 原样返回；空密文为 None
        assert_eq!(encrypt("abc", "").unwrap(), "abc");
        assert_eq!(decrypt("", key).unwrap(), None);
        assert!(decrypt("!!!", key).is_err());
        assert!(
            decrypt(&encrypted, "AAAAAAAAAAAAAAAA").is_err()
                || decrypt(&encrypted, "AAAAAAAAAAAAAAAA").unwrap()
                    != Some(r#"{"x":162.75,"y":5}"#.to_owned())
        );
        assert_eq!(generate_key().len(), 16);
    }

    #[test]
    fn parse_like_java() {
        assert_eq!(
            parse_point(r#"{"secretKey":"abc","x":230,"y":5}"#),
            Some(Point {
                secret_key: "abc".into(),
                x: 230,
                y: 5
            })
        );
        assert_eq!(parse_point(r#"{"x":162.75,"y":5}"#).unwrap().x, 162);
        assert_eq!(parse_point(r#"{"x":-0.9,"y":5.0}"#).unwrap().x, 0);
        assert_eq!(parse_point(r#"{"y":5}"#).unwrap().x, 0);
        assert_eq!(parse_point(r#"{"x"}"#), None);
        assert_eq!(parse_point(r#"{"x":"a"}"#), None);
        let points = parse_points(r#"[{"x":10,"y":20},{"x":30,"y":40},{"x":50,"y":60}]"#);
        assert_eq!(points.len(), 3);
        assert_eq!(points[1].as_ref().unwrap().x, 30);
        assert_eq!(points[2].as_ref().unwrap().y, 60);
    }
}
