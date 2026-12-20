use std::sync::LazyLock;

use regex::Regex;

/// Hibernate `@URL`：空值通过；否则 `new java.net.URL(value)` 不抛 `MalformedURLException`。
pub fn url(value: Option<&str>) -> bool {
    value.is_none_or(|value| value.is_empty() || java_url_parses(value))
}

/// JDK 17 `java.net.URL(String)` 的解析结果是否合法：
/// - 去掉首尾 `<= ' '` 的字符与 `url:` 前缀，取第一个 `/` 之前的 `协议:`，协议需有内置处理器；
/// - `#` 之后是片段，`?` 之后是查询；
/// - `jar:` 需含 `!/` 且前半段本身是合法 URL，`mailto:` 需有非空白收件人；
/// - 其余协议按 `URLStreamHandler#parseURL`：`//` 开头时解析授权段，`[` 开头需是 IPv6 字面量，
///   端口按 `Integer.parseInt`（可带正负号，小于 -1 或溢出非法）。
fn java_url_parses(value: &str) -> bool {
    const PROTOCOLS: [&str; 7] = ["http", "https", "ftp", "file", "jar", "mailto", "jrt"];
    let mut spec = value.trim_matches(|c: char| c <= ' ');
    if spec.len() >= 4 && spec.is_char_boundary(4) && spec[..4].eq_ignore_ascii_case("url:") {
        spec = &spec[4..];
    }
    if spec.starts_with('#') {
        return false;
    }
    let Some(colon) = spec
        .find([':', '/'])
        .filter(|&i| spec.as_bytes()[i] == b':')
    else {
        return false;
    };
    let protocol = spec[..colon].to_ascii_lowercase();
    if !PROTOCOLS.contains(&protocol.as_str()) {
        return false;
    }
    let mut rest = &spec[colon + 1..];
    if let Some(hash) = rest.find('#') {
        rest = &rest[..hash];
    }
    match protocol.as_str() {
        "jar" => rest
            .find("!/")
            .is_some_and(|bang| java_url_parses(&rest[..bang])),
        "mailto" => rest.chars().any(|c| c != ' '),
        _ => authority_parses(rest),
    }
}

/// `URLStreamHandler#parseURL` 的授权段：主机、IPv6 字面量与端口。
fn authority_parses(rest: &str) -> bool {
    let rest = rest.split('?').next().unwrap_or_default();
    if !rest.starts_with("//") || rest.starts_with("////") {
        return true;
    }
    let authority = rest[2..].split('/').next().unwrap_or_default();
    let host = match authority.split_once('@') {
        Some((_, host)) if !host.contains('@') => host,
        Some(_) => return true,
        None => authority,
    };
    let port = if let Some(bracketed) = host.strip_prefix('[') {
        let Some(close) = bracketed.find(']').filter(|&i| i > 1) else {
            return false;
        };
        let literal = bracketed[..close].split('%').next().unwrap_or_default();
        if literal.parse::<std::net::Ipv6Addr>().is_err() {
            return false;
        }
        match &bracketed[close + 1..] {
            "" => None,
            after => match after.strip_prefix(':') {
                Some(port) => Some(port),
                None => return false,
            },
        }
    } else {
        host.split_once(':').map(|(_, port)| port)
    };
    match port.filter(|port| !port.is_empty()) {
        None => true,
        Some(port) => java_parse_int(port).is_some_and(|port| port >= -1),
    }
}

/// `Integer.parseInt(s, 10)`：可带一个正负号；数字按 `Character.digit`（这里支持 ASCII 与全角数字）。
fn java_parse_int(text: &str) -> Option<i32> {
    let (negative, digits) = match text.chars().next()? {
        '-' => (true, &text[1..]),
        '+' => (false, &text[1..]),
        _ => (false, text),
    };
    if digits.is_empty() {
        return None;
    }
    let mut value: i64 = 0;
    for c in digits.chars() {
        let digit = match c {
            '0'..='9' => c as i64 - '0' as i64,
            '\u{FF10}'..='\u{FF19}' => c as i64 - 0xFF10,
            _ => return None,
        };
        value = value * 10 + digit;
        if value > i64::from(i32::MAX) + 1 {
            return None;
        }
    }
    let value = if negative { -value } else { value };
    i32::try_from(value).ok()
}

/// `@NotEmpty`（字符串）：非 null 且长度大于 0。
pub fn not_empty(value: Option<&str>) -> bool {
    value.is_some_and(|value| !value.is_empty())
}

/// `@NotBlank`：非 null 且含非空白字符。
pub fn not_blank(value: Option<&str>) -> bool {
    value.is_some_and(|value| !value.trim().is_empty())
}

/// `@Length(min, max)` / `@Size`（字符串）：null 通过；按 UTF-16 码元计数，与 Java `String#length` 一致。
pub fn length(value: Option<&str>, min: usize, max: usize) -> bool {
    value.is_none_or(|value| {
        let len = value.encode_utf16().count();
        (min..=max).contains(&len)
    })
}

/// `@Pattern`：null 通过，整串匹配（正则需自带 `^…$`）。
pub fn pattern(value: Option<&str>, regex: &Regex) -> bool {
    value.is_none_or(|value| regex.is_match(value))
}

/// `@Email`（Hibernate Validator）：null 和空串通过。这里按常见格式近似校验。
pub fn email(value: Option<&str>) -> bool {
    static EMAIL: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*$")
            .expect("合法的正则")
    });
    value.is_none_or(|value| value.is_empty() || EMAIL.is_match(value))
}

/// yudao `@Mobile`：空串和 null 通过。
pub fn mobile(value: Option<&str>) -> bool {
    static MOBILE: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"^(?:(?:\+|00)86)?1(?:(?:3[\d])|(?:4[0,1,4-9])|(?:5[0-3,5-9])|(?:6[2,5-7])|(?:7[0-8])|(?:8[\d])|(?:9[0-3,5-9]))\d{8}$")
            .expect("合法的正则")
    });
    value.is_none_or(|value| value.is_empty() || MOBILE.is_match(value))
}

/// yudao `@Telephone`：空串和 null 通过；hutool `PhoneUtil.isTel || isPhone`。
pub fn telephone(value: Option<&str>) -> bool {
    static PATTERNS: LazyLock<Vec<Regex>> = LazyLock::new(|| {
        [
            r"^(?:010|02\d|0[3-9]\d{2})-?(?:\d{6,8})$",
            r"^(?:0|86|\+86)?1[3-9]\d{9}$",
            r"^(?:0\d{2,3}[\- ]?[0-9]\d{6,7}|[48]00[\- ]?[0-9]\d{2}[\- ]?\d{4})$",
            r"^(?:0|852|\+852)?\d{8}$",
            r"^(?:0|886|\+886)?(?:|-)09\d{8}$",
            r"^(?:0|853|\+853)?(?:|-)6\d{7}$",
        ]
        .iter()
        .map(|pattern| Regex::new(pattern).expect("合法的正则"))
        .collect()
    });
    value.is_none_or(|value| value.is_empty() || PATTERNS.iter().any(|regex| regex.is_match(value)))
}

/// yudao `@InEnum`（单值）：null 通过。失败文案为 `必须在指定范围 [a, b]`（`List#toString`）。
pub fn in_enum<T: PartialEq + std::fmt::Display>(
    value: Option<T>,
    allowed: &[T],
) -> Result<(), String> {
    match value {
        Some(value) if !allowed.contains(&value) => {
            let list: Vec<String> = allowed.iter().map(ToString::to_string).collect();
            Err(format!("必须在指定范围 [{}]", list.join(", ")))
        }
        _ => Ok(()),
    }
}

/// yudao `@InEnum(message = "...")`：文案里的 `{value}` 替换为 `[a, b]`。
pub fn in_enum_message<T: PartialEq + std::fmt::Display>(
    value: Option<T>,
    allowed: &[T],
    message: &str,
) -> Result<(), String> {
    in_enum(value, allowed).map_err(|default| {
        let list = default.trim_start_matches("必须在指定范围 ");
        message.replace("{value}", list)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rules() {
        assert!(!not_empty(None));
        assert!(!not_empty(Some("")));
        assert!(length(None, 4, 16));
        assert!(!length(Some("abc"), 4, 16));
        assert!(mobile(Some("15601691300")));
        assert!(!mobile(Some("1560169130")));
        assert!(telephone(Some("010-12345678")));
        assert!(email(Some("a@b.cn")));
        // @URL 按 java.net.URL 解析：端口非数字、小于 -1 或溢出非法，-1 与空端口合法
        assert!(url(Some("http://a.com:8080/a.png")));
        assert!(url(Some("http://a.com:/a.png")));
        assert!(url(Some("http://a.com:-1/a.png")));
        assert!(url(Some("http://a.com:+80")));
        assert!(url(Some("http://[::1]:8080/x")));
        assert!(url(Some("http://a b.com/x?y=1#z")));
        assert!(url(Some(" HTTP://a.com ")));
        assert!(url(Some("jar:file:/a.jar!/b")));
        assert!(url(Some("mailto:a@b.cn")));
        assert!(!url(Some("http://a.com:8x/a.png")));
        assert!(!url(Some("ftp://a.com:2x")));
        assert!(!url(Some("http://a.com:-2/a.png")));
        assert!(!url(Some("http://a.com:99999999999")));
        assert!(!url(Some("http://[zz]:80")));
        assert!(!url(Some("http://[::1]x")));
        assert!(!url(Some("jar:file:/a.jar")));
        assert!(!url(Some("mailto:  ")));
        assert!(!url(Some("a.com/x")));
        assert!(!url(Some("gopher://a.com")));
        assert!(!email(Some("a@")));
        assert_eq!(
            in_enum(Some(3), &[0, 1]),
            Err("必须在指定范围 [0, 1]".to_owned())
        );
    }
}
