//! 文件名先当作 URI 解析，对应 Tika `MimeTypes.detect` 里的 `new URI(resourceName)`。
//!
//! 只保留用到的结果：协议与解码后的路径。解析规则同 `java.net.URI`（RFC 2396），空格、反斜杠、不完整的 `%`
//! 转义都不合法，此时文件名按原文使用。

use std::net::Ipv6Addr;

use percent_encoding::percent_decode_str;

const MARK: &str = "-_.!~*'()";
/// 查询串、片段与不透明部分。
const URIC: &str = ";/?:@&=+$,[]";
const PATH: &str = ":@&=+$,;/";
const REGISTRY_NAME: &str = "$,;:@&=+";

pub(super) struct Uri {
    /// 协议以 `http` 开头。
    pub(super) is_http: bool,
    /// 不透明地址（如 `a:b.png`）没有路径。
    pub(super) path: Option<String>,
}

/// `Character.isSpaceChar`。
fn is_space_char(c: char) -> bool {
    matches!(
        c,
        ' ' | '\u{a0}' | '\u{1680}' | '\u{2000}'
            ..='\u{200a}' | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}'
    )
}

/// 每个字符都是字母数字、`allowed`、合法的 `%XX`，或既非空白也非控制字符的非 ASCII 字符。
fn is_valid(text: &str, allowed: &str) -> bool {
    text.char_indices().all(|(index, c)| match c {
        '%' => text
            .as_bytes()
            .get(index + 1..index + 3)
            .is_some_and(|digits| digits.iter().all(u8::is_ascii_hexdigit)),
        c if c.is_ascii() => c.is_ascii_alphanumeric() || MARK.contains(c) || allowed.contains(c),
        c => c > '\u{80}' && !is_space_char(c) && !c.is_control(),
    })
}

impl Uri {
    /// 不合法时为 `None`。
    pub(super) fn parse(text: &str) -> Option<Self> {
        let (text, fragment) = match text.split_once('#') {
            Some((text, fragment)) => (text, fragment),
            None => (text, ""),
        };
        if !is_valid(fragment, URIC) {
            return None;
        }
        let scheme_end = text
            .find([':', '/', '?'])
            .filter(|index| text[*index..].starts_with(':'));
        let Some(end) = scheme_end else {
            return Some(Self {
                is_http: false,
                path: Some(parse_hierarchical(text)?),
            });
        };
        let (scheme, rest) = (&text[..end], &text[end + 1..]);
        let valid = scheme.starts_with(|c: char| c.is_ascii_alphabetic())
            && scheme
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || "+-.".contains(c));
        if !valid {
            return None;
        }
        let path = if rest.starts_with('/') {
            Some(parse_hierarchical(rest)?)
        } else if !rest.is_empty() && is_valid(rest, URIC) {
            None
        } else {
            return None;
        };
        Some(Self {
            is_http: scheme.starts_with("http"),
            path,
        })
    }
}

/// `[//authority]path[?query]`，返回解码后的路径。
fn parse_hierarchical(text: &str) -> Option<String> {
    let (text, query) = text
        .split_once('?')
        .map_or((text, None), |(text, query)| (text, Some(query)));
    if !is_valid(query.unwrap_or_default(), URIC) {
        return None;
    }
    let path = match text.strip_prefix("//") {
        Some(rest) => {
            let (authority, path) = rest.split_at(rest.find('/').unwrap_or(rest.len()));
            if !is_valid(authority, REGISTRY_NAME) && !is_ipv6_server(authority) {
                return None;
            }
            path
        }
        None => text,
    };
    is_valid(path, PATH).then(|| percent_decode_str(path).decode_utf8_lossy().into_owned())
}

/// `[用户信息@][IPv6 地址][:端口]`。
fn is_ipv6_server(authority: &str) -> bool {
    let host = authority
        .rsplit_once('@')
        .map_or(authority, |(_, host)| host);
    let Some((address, port)) = host.strip_prefix('[').and_then(|host| host.split_once(']')) else {
        return false;
    };
    let (address, scope) = match address.split_once('%') {
        Some((address, scope)) => (address, Some(scope)),
        None => (address, None),
    };
    address.parse::<Ipv6Addr>().is_ok()
        && scope != Some("")
        && (port.is_empty()
            || port
                .strip_prefix(':')
                .is_some_and(|port| port.bytes().all(|byte| byte.is_ascii_digit())))
}
