//! 上传部分的 `Content-Disposition`，按 Spring `ContentDisposition#parse` 取文件名
//! （`StandardMultipartHttpServletRequest` 以此区分文件与表单字段，解码 RFC 2047 编码字）。
//!
//! - `filename*` 无论先后都覆盖 `filename`，`filename` 只取第一个；
//! - 参数名不分大小写，`filename =`（等号前有空格）不是文件名；
//! - `filename` 以 `=?` 开头时按 RFC 2047 解码（`B`、`Q`），含反斜杠时去掉引用对；
//! - 没有文件名的部分是表单字段。

use percent_encoding::percent_decode_str;

/// 解析出的文件名；没有时该部分不是文件。
pub(super) fn filename(header: &str) -> Option<String> {
    let parts = tokenize(header);
    let mut filename: Option<String> = None;
    for part in parts.iter().skip(1) {
        let Some(eq) = part.find('=') else { continue };
        let attribute = &part[..eq];
        let rest = &part[eq + 1..];
        let value = if rest.starts_with('"') && part.ends_with('"') && rest.len() >= 2 {
            &rest[1..rest.len() - 1]
        } else {
            rest
        };
        if attribute.eq_ignore_ascii_case("filename*") {
            filename = Some(extended(value));
        } else if attribute.eq_ignore_ascii_case("filename") && filename.is_none() {
            filename = Some(if value.starts_with("=?") {
                rfc2047(value).unwrap_or_else(|| value.to_owned())
            } else if value.contains('\\') {
                unquote_pairs(value)
            } else {
                value.to_owned()
            });
        }
    }
    filename
}

/// 按 `;` 切分，双引号内的 `;` 不切（`\"` 不结束引号），各段去首尾空白。
fn tokenize(header: &str) -> Vec<String> {
    let mut parts = Vec::new();
    let mut current = String::new();
    let mut quoted = false;
    let mut escaped = false;
    for c in header.chars() {
        match c {
            '"' if !escaped => {
                quoted = !quoted;
                current.push(c);
            }
            ';' if !quoted => {
                parts.push(current.trim().to_owned());
                current.clear();
            }
            _ => current.push(c),
        }
        escaped = c == '\\' && !escaped;
    }
    parts.push(current.trim().to_owned());
    parts
}

/// `filename*=charset'lang'percent-encoded`；没有两个单引号时整体按 UTF-8 百分号解码。
fn extended(value: &str) -> String {
    let rest = match value.find('\'') {
        Some(first) => match value[first + 1..].find('\'') {
            Some(second) => {
                let charset = value[..first].trim();
                let encoded = &value[first + 1 + second + 1..];
                return decode_percent(encoded, charset.eq_ignore_ascii_case("ISO-8859-1"));
            }
            None => value,
        },
        None => value,
    };
    decode_percent(rest, false)
}

fn decode_percent(text: &str, latin1: bool) -> String {
    let bytes: Vec<u8> = percent_decode_str(text).collect();
    if latin1 {
        bytes.iter().map(|b| char::from(*b)).collect()
    } else {
        String::from_utf8_lossy(&bytes).into_owned()
    }
}

fn unquote_pairs(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    let mut chars = value.chars();
    while let Some(c) = chars.next() {
        if c == '\\' {
            if let Some(next) = chars.next() {
                out.push(next);
            }
        } else {
            out.push(c);
        }
    }
    out
}

/// `=?charset?B?text?=` 或 `=?charset?Q?text?=`，可由多个编码字相连（以空白分隔）。
fn rfc2047(value: &str) -> Option<String> {
    let mut out = String::new();
    for word in value.split_ascii_whitespace() {
        let inner = word.strip_prefix("=?")?.strip_suffix("?=")?;
        let mut fields = inner.splitn(3, '?');
        let charset = fields.next()?;
        let encoding = fields.next()?;
        let text = fields.next()?;
        let bytes = match encoding {
            "B" | "b" => base64(text)?,
            "Q" | "q" => quoted_printable(text)?,
            _ => return None,
        };
        if charset.eq_ignore_ascii_case("ISO-8859-1") {
            out.extend(bytes.iter().map(|b| char::from(*b)));
        } else {
            out.push_str(&String::from_utf8_lossy(&bytes));
        }
    }
    Some(out)
}

fn base64(text: &str) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    let mut buffer = 0u32;
    let mut bits = 0;
    for c in text.bytes() {
        let digit = match c {
            b'A'..=b'Z' => c - b'A',
            b'a'..=b'z' => c - b'a' + 26,
            b'0'..=b'9' => c - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            b'=' => break,
            _ => return None,
        };
        buffer = (buffer << 6) | u32::from(digit);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((buffer >> bits) as u8);
            buffer &= (1 << bits) - 1;
        }
    }
    Some(out)
}

fn quoted_printable(text: &str) -> Option<Vec<u8>> {
    let bytes = text.as_bytes();
    let mut out = Vec::new();
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'_' => out.push(b' '),
            b'=' => {
                let hex = text.get(i + 1..i + 3)?;
                out.push(u8::from_str_radix(hex, 16).ok()?);
                i += 2;
            }
            other => out.push(other),
        }
        i += 1;
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::filename;

    #[test]
    fn follows_spring_parse() {
        assert_eq!(
            filename("form-data; name=\"file\"; filename=\"a.png\"").as_deref(),
            Some("a.png")
        );
        assert_eq!(
            filename("; filename=\"b.png\"; filename*=UTF-8''%E4%B8%AD.png").as_deref(),
            Some("中.png")
        );
        assert_eq!(
            filename("; filename*=UTF-8''%E4%B8%AD.png; filename=\"b.png\"").as_deref(),
            Some("中.png")
        );
        assert_eq!(filename("; FILENAME=\"a.png\"").as_deref(), Some("a.png"));
        assert_eq!(
            filename("; filename=\"=?UTF-8?B?5Lit5paHLnBuZw==?=\"").as_deref(),
            Some("中文.png")
        );
        assert_eq!(filename("; filename =\"a.png\""), None);
        assert_eq!(filename("form-data; name=\"directory\""), None);
        assert_eq!(
            filename("form-data; filename=\"a;b.png\"").as_deref(),
            Some("a;b.png")
        );
        assert_eq!(
            filename("form-data; filename=\"a\\\"b.png\"").as_deref(),
            Some("a\"b.png")
        );
        assert_eq!(filename("form-data; filename=\"\"").as_deref(), Some(""));
    }
}
