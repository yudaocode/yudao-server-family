//! 上传部件的文件名，按 Spring `ContentDisposition#parse` 解析
//! （`StandardMultipartHttpServletRequest` 以此区分文件与表单字段）；格式错误时整个请求按系统异常返回。
//!
//! - 参数名不分大小写，`filename =`（等号前有空格）不是文件名；
//! - `filename*` 无论先后都覆盖 `filename`，`filename` 只取第一个；
//! - `filename` 以 `=?` 开头时按 RFC 2047 解码。

use std::sync::LazyLock;

use base64::Engine;
use base64::engine::{DecodePaddingMode, GeneralPurpose, GeneralPurposeConfig};
use encoding_rs::Encoding;
use regex::Regex;

use crate::common::exception::{Error, Result};
use crate::common::util::str::decode_utf8;

static BASE64_WORD: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"=\?([0-9a-zA-Z_-]+)\?B\?([+/0-9a-zA-Z]+=*)\?=").expect("固定的正则")
});
static QUOTED_WORD: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"=\?([0-9a-zA-Z_-]+)\?Q\?([!->@-~]+)\?=").expect("固定的正则"));

/// 同 `Base64.getDecoder()`：可以没有填充，末尾多余的位忽略。有填充时长度须是 4 的倍数，由调用处检查。
const BASE64: GeneralPurpose = GeneralPurpose::new(
    &base64::alphabet::STANDARD,
    GeneralPurposeConfig::new()
        .with_decode_allow_trailing_bits(true)
        .with_decode_padding_mode(DecodePaddingMode::Indifferent),
);

/// 文件名；没有时该部件是表单字段。
pub(super) fn filename(disposition: &str) -> Result<Option<String>> {
    let mut filename = None;
    let mut params = split_params(disposition).into_iter();
    if params.next().is_none_or(str::is_empty) {
        return Err(malformed());
    }
    for param in params.filter(|param| !param.is_empty()) {
        let (key, value) = param.split_once('=').ok_or_else(malformed)?;
        let value = match value.strip_prefix('"') {
            // 只有一个引号时，Java 截取子串越界
            Some("") => return Err(malformed()),
            Some(rest) => rest.strip_suffix('"').unwrap_or(value),
            None => value,
        };
        if key.eq_ignore_ascii_case("filename*") {
            filename = Some(extended(value)?);
        } else if key.eq_ignore_ascii_case("filename") && filename.is_none() {
            filename = Some(if value.starts_with("=?") {
                encoded_words(value)?
            } else {
                unquote_pairs(value)
            });
        } else if key.eq_ignore_ascii_case("size") && value.parse::<i64>().is_err() {
            return Err(malformed());
        }
    }
    Ok(filename)
}

fn malformed() -> Error {
    Error::internal("Content-Disposition 格式不正确")
}

/// 按 `;` 切分，双引号内的 `;` 不切（`\"` 不结束引号），各段去首尾空白。第一段是类型，不识别引号。
fn split_params(disposition: &str) -> Vec<&str> {
    let mut params = Vec::new();
    let mut start = 0;
    let (mut quoted, mut escaped) = (false, false);
    for (at, c) in disposition.char_indices() {
        if c == ';' && !quoted {
            params.push(&disposition[start..at]);
            start = at + 1;
        } else if c == '"' && !escaped && !params.is_empty() {
            quoted = !quoted;
        }
        escaped = c == '\\' && !escaped && !params.is_empty();
    }
    params.push(&disposition[start..]);
    params
        .into_iter()
        .map(|param| param.trim_matches(|c| c <= ' '))
        .collect()
}

/// RFC 5987 `charset'lang'percent-encoded`，只支持 UTF-8 与 ISO-8859-1；没有两个单引号时按 US-ASCII。
fn extended(value: &str) -> Result<String> {
    let mut fields = value.splitn(3, '\'');
    let (charset, text) = match (fields.next(), fields.next(), fields.next()) {
        (Some(charset), Some(_), Some(text)) => {
            match Charset::for_name(charset.trim_matches(|c| c <= ' '))? {
                charset @ (Charset::Utf8 | Charset::Latin1) => (charset, text),
                _ => return Err(malformed()),
            }
        }
        _ => (Charset::Ascii, value),
    };
    let mut bytes = Vec::with_capacity(text.len());
    let mut rest = text;
    while let Some(c) = rest.chars().next() {
        if c.is_ascii_alphanumeric() || "!#$&+-.^_`|~".contains(c) {
            bytes.push(c as u8);
            rest = &rest[1..];
        } else {
            // `Integer.parseInt(text, 16)`，允许正负号
            let hex = rest.strip_prefix('%').and_then(|rest| rest.get(..2));
            let byte = hex.and_then(|hex| i32::from_str_radix(hex, 16).ok());
            bytes.push(byte.ok_or_else(malformed)? as u8);
            rest = &rest[3..];
        }
    }
    Ok(charset.decode(&bytes))
}

/// `=?charset?B?text?=` 或 `=?charset?Q?text?=`，可由多个相连；编码字以外的内容丢弃，没有编码字时取原文。
fn encoded_words(value: &str) -> Result<String> {
    let base64 = BASE64_WORD.is_match(value);
    let pattern = if base64 { &BASE64_WORD } else { &QUOTED_WORD };
    if !pattern.is_match(value) {
        return Ok(value.to_owned());
    }
    let mut text = String::new();
    for word in pattern.captures_iter(value) {
        let charset = Charset::for_name(&word[1])?;
        let bytes = if !base64 {
            quoted_printable(&word[2])?
        } else if word[2].ends_with('=') && word[2].len() % 4 != 0 {
            return Err(malformed());
        } else {
            BASE64.decode(&word[2]).map_err(|_| malformed())?
        };
        text += &charset.decode(&bytes);
    }
    Ok(text)
}

fn quoted_printable(text: &str) -> Result<Vec<u8>> {
    let mut bytes = Vec::with_capacity(text.len());
    let mut rest = text.as_bytes();
    while let [byte, tail @ ..] = rest {
        rest = tail;
        match (byte, tail) {
            (b'_', _) => bytes.push(b' '),
            (b'=', [high, low, tail @ ..]) => {
                let digit = |byte: &u8| char::from(*byte).to_digit(16).ok_or_else(malformed);
                bytes.push((digit(high)? << 4 | digit(low)?) as u8);
                rest = tail;
            }
            _ => bytes.push(*byte),
        }
    }
    Ok(bytes)
}

/// 只还原 `\"` 与 `\\`，其它反斜杠保留（如 `C:\a.png`）。
fn unquote_pairs(value: &str) -> String {
    let mut text = String::with_capacity(value.len());
    let mut chars = value.chars().peekable();
    while let Some(c) = chars.next() {
        match chars.peek() {
            Some(&next @ ('"' | '\\')) if c == '\\' => {
                text.push(next);
                chars.next();
            }
            _ => text.push(c),
        }
    }
    text
}

enum Charset {
    Utf8,
    Latin1,
    Ascii,
    Other(&'static Encoding),
}

impl Charset {
    /// `Charset.forName`，不支持的字符集报错。
    fn for_name(name: &str) -> Result<Self> {
        Ok(match name.to_ascii_lowercase().as_str() {
            "utf-8" | "utf8" => Self::Utf8,
            // 编码库按 WHATWG 把这两种当作 windows-1252，与 Java 不同
            "iso-8859-1" | "iso8859-1" | "iso8859_1" | "latin1" => Self::Latin1,
            "us-ascii" | "ascii" => Self::Ascii,
            _ => Self::Other(Encoding::for_label(name.as_bytes()).ok_or_else(malformed)?),
        })
    }

    fn decode(&self, bytes: &[u8]) -> String {
        match self {
            Self::Utf8 => decode_utf8(bytes),
            Self::Latin1 => bytes.iter().map(|byte| char::from(*byte)).collect(),
            Self::Ascii => bytes
                .iter()
                .map(|byte| {
                    if byte.is_ascii() {
                        char::from(*byte)
                    } else {
                        '\u{fffd}'
                    }
                })
                .collect(),
            Self::Other(encoding) => encoding.decode_without_bom_handling(bytes).0.into_owned(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 期望值取自固定 Java 9be291b8 的 spring-web 6.2.19 `ContentDisposition#parse`；`None` 是没有文件名。
    #[test]
    fn filename_follows_spring() {
        for (param, expected) in [
            ("name=\"file\"", None),
            ("filename =a.png", None),
            ("filename=\"\"", Some("")),
            ("FileName=\"a;b.png\";", Some("a;b.png")),
            ("filename=a.png; filename=b.png", Some("a.png")),
            (
                "filename=b.png; filename*=UTF-8''%E4%B8%AD.png",
                Some("中.png"),
            ),
            (
                "filename*=UTF-8''%E4%B8%AD.png; filename=b.png",
                Some("中.png"),
            ),
            ("filename*=ISO-8859-1''%E9.png", Some("é.png")),
            ("filename*=%E9.png", Some("\u{fffd}.png")),
            // 只还原引号与反斜杠
            (r"filename=C:\a\b.png", Some(r"C:\a\b.png")),
            (r#"filename="C:\\a\\b.png""#, Some(r"C:\a\b.png")),
            (r#"filename="a\"b.png""#, Some("a\"b.png")),
            // 编码字以外的内容丢弃，只认大写的 B、Q
            (
                "filename=\"=?UTF-8?B?5Lit?= =?UTF-8?B?5paH?=\"",
                Some("中文"),
            ),
            ("filename=\"=?UTF-8?Q?=E4=B8=AD_a?=b\"", Some("中 a")),
            ("filename=\"=?GBK?B?1tA=?=\"", Some("中")),
            ("filename=\"=?UTF-8?b?YQ==?=\"", Some("=?UTF-8?b?YQ==?=")),
        ] {
            let actual = filename(&format!("form-data; {param}")).unwrap();
            assert_eq!(actual.as_deref(), expected, "{param}");
        }
        for param in [
            "filename",
            "filename=\"",
            "filename=a; size=a",
            "filename*=GBK''a",
            "filename*=UTF-8''a b",
            "filename*=UTF-8''%2",
            "filename=\"=?none?Q?a?=\"",
            "filename=\"=?UTF-8?Q?=ZZ?=\"",
            "filename=\"=?UTF-8?B?YQ=?=\"",
        ] {
            let error = filename(&format!("form-data; {param}")).unwrap_err();
            assert_eq!(error.code(), 500, "{param}");
        }
    }
}
