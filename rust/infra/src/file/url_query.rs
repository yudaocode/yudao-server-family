//! 登记文件时去掉 URL 的查询串，对应 Java `HttpUtils.removeUrlQuery`：hutool `UrlBuilder` 用 `java.net.URL`
//! 解析地址，再重新拼出 `协议://主机[:端口]路径`。

use std::net::Ipv6Addr;

use percent_encoding::percent_decode_str;
use yudao_framework::common::util::str::{
    decode_utf8, is_hutool_blank, is_java_whitespace, trim_space_and_c0_controls,
};
use yudao_framework::{Error, Result};

use super::path::encode_url_path_segment;

/// 不含 `?` 时原样返回；否则去掉用户信息、查询串与片段，协议转小写，路径逐段解码（`+` 保持字面，不完整的 `%`
/// 原样保留）后重新编码。`java.net.URL` 解析不了的地址，hutool 当作本地文件路径，得到 `file:` 加绝对路径。
pub(super) fn remove_url_query(url: String) -> Result<String> {
    if !url.contains('?') {
        return Ok(url);
    }
    let text = url.trim_matches(is_hutool_blank);
    if text.starts_with("classpath:") {
        // hutool 按类路径资源查找，查不到时 Java 抛空指针。文案固定、不带原地址：系统异常会写进日志，地址可能带签名
        return Err(Error::internal("文件 URL 无法解析"));
    }
    match parse(text) {
        Some((prefix, path)) => Ok(prefix + &rebuild_path(path)),
        // Hutool's UrlBuilder rejects malformed bracketed HTTP(S) authorities.
        // Treat those as a system error instead of silently turning a caller
        // supplied URL into a local `file:` URL. Other legacy fallbacks remain.
        None if looks_like_absolute_url(text) => Err(Error::internal("文件 URL 无法解析")),
        None => local_file_url(text),
    }
}

fn looks_like_absolute_url(text: &str) -> bool {
    let lower = text.to_ascii_lowercase();
    (lower.starts_with("http://[") || lower.starts_with("https://["))
        && !text[8..].contains(']')
}

/// `URL(String)` 与 `URLStreamHandler#parseURL`：返回 `协议:[//主机[:端口]]` 与路径，解析不了时为 `None`。
fn parse(text: &str) -> Option<(String, &str)> {
    let mut spec = trim_space_and_c0_controls(text);
    if spec
        .get(..4)
        .is_some_and(|head| head.eq_ignore_ascii_case("url:"))
    {
        spec = &spec[4..];
    }
    let (scheme, rest) = spec.split_once(':')?;
    let scheme = scheme.to_ascii_lowercase();
    // JDK 自带的协议，其余报 unknown protocol
    if !matches!(
        scheme.as_str(),
        "http" | "https" | "ftp" | "file" | "mailto"
    ) {
        return None;
    }
    let mut prefix = scheme + ":";
    let rest = rest.split_once('#').map_or(rest, |(head, _)| head);
    if prefix == "mailto:" {
        if rest.chars().all(is_java_whitespace) {
            return None;
        }
        return Some((prefix, rest.rsplit_once('?').map_or(rest, |(path, _)| path)));
    }
    let rest = rest.split_once('?').map_or(rest, |(head, _)| head);
    let authority_and_path = rest
        .strip_prefix("//")
        .filter(|_| !rest.starts_with("////"));
    let Some(authority_and_path) = authority_and_path else {
        return Some((prefix, rest));
    };
    let end = authority_and_path
        .find('/')
        .unwrap_or(authority_and_path.len());
    let (authority, path) = authority_and_path.split_at(end);
    let host = parse_host(authority)?;
    if !host.is_empty() {
        prefix.push_str("//");
        prefix.push_str(&host);
    }
    Some((prefix, path))
}

/// `主机[:端口]`，去掉用户信息；含多个 `@` 时主机与端口都为空。
fn parse_host(authority: &str) -> Option<String> {
    let server = match authority.split_once('@') {
        Some((_, server)) if server.contains('@') => return Some(String::new()),
        Some((_, server)) => server,
        None => authority,
    };
    let (host, port) = if server.starts_with('[') {
        let end = server.find(']')?;
        let literal = &server[1..end];
        let address = match literal.split_once('%') {
            Some((_, "")) => return None,
            Some((address, _)) => address,
            None => literal,
        };
        address.parse::<Ipv6Addr>().ok()?;
        let port = &server[end + 1..];
        if !port.is_empty() && !port.starts_with(':') {
            return None;
        }
        (&server[..=end], port.strip_prefix(':').unwrap_or(port))
    } else {
        server.split_once(':').unwrap_or((server, ""))
    };
    if host.chars().any(is_illegal_in_host) {
        return None;
    }
    let port = if port.is_empty() {
        -1
    } else {
        port.parse::<i32>().ok()?
    };
    match port {
        ..-1 => None,
        -1 => Some(host.to_owned()),
        _ => Some(format!("{host}:{port}")),
    }
}

/// `IPAddressUtil#checkHostString`：控制字符，以及规范化后含 `/ ? # @ :` 的字符。
fn is_illegal_in_host(c: char) -> bool {
    c.is_ascii_control()
        || matches!(
            c,
            '\u{2047}'
                ..='\u{2049}'
                    | '\u{2100}'
                    | '\u{2101}'
                    | '\u{2105}'
                    | '\u{2106}'
                    | '\u{2a74}'
                    | '\u{fe55}'
                    | '\u{fe56}'
                    | '\u{fe5f}'
                    | '\u{fe6b}'
                    | '\u{ff03}'
                    | '\u{ff0f}'
                    | '\u{ff1a}'
                    | '\u{ff1f}'
                    | '\u{ff20}'
        )
}

/// hutool `UrlPath`：去掉首尾各一个 `/` 与空白后按 `/` 切段，结尾的 `/` 保留。
fn rebuild_path(path: &str) -> String {
    let trimmed = path.trim_matches(is_hutool_blank);
    let trimmed = trimmed.strip_prefix('/').unwrap_or(trimmed);
    let trimmed = trimmed.strip_suffix('/').unwrap_or(trimmed);
    let trimmed = trimmed.trim_matches(is_hutool_blank);
    let mut result = String::new();
    if !trimmed.is_empty() {
        for segment in trimmed.split('/') {
            let bytes: Vec<u8> = percent_decode_str(segment).collect();
            result.push('/');
            result.push_str(&encode_url_path_segment(&decode_utf8(&bytes)));
        }
    }
    if path.ends_with('/') && !result.ends_with('/') {
        result.push('/');
    }
    result
}

/// `new File(text).toURI()`：相对路径拼在进程的工作目录之后，合并重复的 `/`，不处理 `.` 与 `..`。
fn local_file_url(text: &str) -> Result<String> {
    let mut path = if text.starts_with('/') {
        String::new()
    } else {
        let directory = std::env::current_dir().map_err(Error::internal)?;
        directory.to_string_lossy().into_owned() + "/"
    };
    path.push_str(text);
    let mut result = "file:".to_owned();
    for segment in path.split('/').filter(|segment| !segment.is_empty()) {
        result.push('/');
        result.push_str(&encode_url_path_segment(segment));
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::super::path::encode_url_path;
    use super::*;

    /// 期望取自 hutool 5.8.48、JDK 17 的实跑结果。
    #[test]
    fn follows_java() {
        for (input, expected) in [
            // 不含 `?` 时不解析
            ("http://a.com/b.png", "http://a.com/b.png"),
            ("not a url #x", "not a url #x"),
            ("http://a.com/a\u{1}.png", "http://a.com/a\u{1}.png"),
            // 查询串、片段、用户信息去掉，协议转小写
            ("http://a.com/b.png?x=1#f", "http://a.com/b.png"),
            ("http://a.com/x#f?y", "http://a.com/x"),
            ("http://user:pw@a.com/b?x=1", "http://a.com/b"),
            ("HTTP://A.COM/X?y=1", "http://A.COM/X"),
            ("ftp://a.com/x?y", "ftp://a.com/x"),
            ("mailto:a@b.com?x=1", "mailto:/a@b.com"),
            (" \thttp://a.com/a.png?x=1\n", "http://a.com/a.png"),
            // 端口
            (
                "https://a.com:8443/b/c.png?sig=1",
                "https://a.com:8443/b/c.png",
            ),
            ("http://[::1]:80/x?y=1", "http://[::1]:80/x"),
            ("http://a.com:/x?y", "http://a.com/x"),
            // 路径
            ("http://a.com?x=1", "http://a.com"),
            ("http://a.com/?x=1", "http://a.com/"),
            ("http://a.com/x/?y=1", "http://a.com/x/"),
            ("http://a.com//x?y=1", "http://a.com//x"),
            ("http://a.com/x;p=1?y=1", "http://a.com/x;p=1"),
            ("http://a.com/~x'?y", "http://a.com/~x'"),
            ("http://a.com/x%7E?y", "http://a.com/x~"),
            ("http://a.com/a%25b?y", "http://a.com/a%25b"),
            ("http://a.com/a%2Fb.png?x=1", "http://a.com/a%2Fb.png"),
            ("http://a.com/a+b.png?x=1", "http://a.com/a+b.png"),
            ("http://a.com/a b.png?x=1", "http://a.com/a%20b.png"),
            (
                "http://a.com/中%E6%96%87.png?x=1",
                "http://a.com/%E4%B8%AD%E6%96%87.png",
            ),
            // 控制字符与不完整的 `%` 编码后保留
            ("http://a.com/a\u{1}.png?x=1", "http://a.com/a%01.png"),
            ("http://a.com/a\u{7f}.png?x=1", "http://a.com/a%7F.png"),
            ("http://a.com/a%zz?z", "http://a.com/a%25zz"),
        ] {
            assert_eq!(
                remove_url_query(input.into()).unwrap(),
                expected,
                "{input:?}"
            );
        }
    }

    /// 没有协议、协议不认识、主机或端口不合法：当作工作目录下的文件路径。
    #[test]
    fn unparsable_url_is_local_file() {
        let directory = std::env::current_dir().unwrap();
        let directory = encode_url_path(&directory.to_string_lossy());
        for (input, expected) in [
            ("a.png?x=1", "/a.png%3Fx=1"),
            ("?x=1", "/%3Fx=1"),
            ("../a//b?x", "/../a/b%3Fx"),
            ("s3://bucket/a.png?x=1", "/s3:/bucket/a.png%3Fx=1"),
            ("http://a.com:x/y?z", "/http:/a.com:x/y%3Fz"),
            ("http://a\u{1}b.com/y?z", "/http:/a%01b.com/y%3Fz"),
        ] {
            assert_eq!(
                remove_url_query(input.into()).unwrap(),
                format!("file:{directory}{expected}"),
                "{input:?}"
            );
        }
        assert_eq!(remove_url_query("/a/b?x".into()).unwrap(), "file:/a/b%3Fx");
        let error = remove_url_query("classpath:a?sig=secret".into()).unwrap_err();
        assert_eq!(error.to_string(), "文件 URL 无法解析");
        let error = remove_url_query("https://[::1/a.png?sig=secret".into()).unwrap_err();
        assert_eq!(error.to_string(), "文件 URL 无法解析");
    }
}
