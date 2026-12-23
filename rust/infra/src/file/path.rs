//! 路径校验与 URL 编解码，对应 Java `FilePathUtils`、`HttpUtils` 的相关方法。

use std::sync::LazyLock;

use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, percent_decode_str, utf8_percent_encode};
use regex::Regex;
use yudao_framework::{Error, Result};

use crate::enums::error_code::FILE_PATH_INVALID;

/// 盘符：首个 UTF-16 码元满足 `Character.isLetter`，后接冒号。`char::is_alphabetic` 还包含罗马数字等，不能用。
static DRIVE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\A[\p{L}&&[\x00-\x{FFFF}]]:").expect("合法的正则"));

/// 不能是绝对路径、不能含反斜杠或空字符、不能是盘符路径、不能有空段、`.`、`..`。
fn is_path_valid(path: &str) -> bool {
    if path.starts_with('/') || path.starts_with('\\') {
        return false;
    }
    if path.contains('\\') || path.contains('\0') {
        return false;
    }
    if DRIVE.is_match(path) {
        return false;
    }
    path.split('/')
        .all(|segment| !segment.is_empty() && segment != "." && segment != "..")
}

/// `validateFileName`：空值原样返回；否则不能带目录。
pub(super) fn validate_file_name(name: Option<String>) -> Result<Option<String>> {
    match name {
        Some(name) if !name.is_empty() => {
            if !is_path_valid(&name) || name.contains('/') {
                return Err(Error::service(FILE_PATH_INVALID));
            }
            Ok(Some(name))
        }
        other => Ok(other),
    }
}

pub(super) fn is_directory_valid(directory: Option<&str>) -> bool {
    directory.is_none_or(|directory| directory.is_empty() || is_path_valid(directory))
}

pub(super) fn validate_directory(directory: Option<&str>) -> Result<()> {
    if is_directory_valid(directory) {
        Ok(())
    } else {
        Err(Error::service(FILE_PATH_INVALID))
    }
}

pub(super) fn validate_path(path: &str) -> Result<()> {
    if !path.is_empty() && is_path_valid(path) {
        Ok(())
    } else {
        Err(Error::service(FILE_PATH_INVALID))
    }
}

/// Hutool `FileUtil.extName`：最后一个 `.` 之后，含路径分隔符时为空；`tar.gz` 等按两段取。
pub(super) fn ext_name(name: &str) -> &str {
    let Some((stem, ext)) = name.rsplit_once('.') else {
        return "";
    };
    if let Some(second) = stem.rfind('.') {
        let compound = &name[second + 1..];
        let special = ["tar.bz2", "tar.Z", "tar.gz", "tar.xz"];
        if special.iter().any(|suffix| compound.contains(suffix)) {
            return compound;
        }
    }
    if ext.contains(['/', '\\']) { "" } else { ext }
}

/// Hutool `FileUtil.getName`：最后一个 `/` 或 `\` 之后。
pub(super) fn file_name(path: &str) -> &str {
    let trimmed = path.trim_end_matches(['/', '\\']);
    match trimmed.rfind(['/', '\\']) {
        Some(index) => &trimmed[index + 1..],
        None => trimmed,
    }
}

/// Spring `UriUtils.encodePathSegment`：保留 RFC 3986 pchar（unreserved、sub-delims、`:`、`@`）。
const PATH_SEGMENT: &AsciiSet = &NON_ALPHANUMERIC
    .remove(b'-')
    .remove(b'.')
    .remove(b'_')
    .remove(b'~')
    .remove(b'!')
    .remove(b'$')
    .remove(b'&')
    .remove(b'\'')
    .remove(b'(')
    .remove(b')')
    .remove(b'*')
    .remove(b'+')
    .remove(b',')
    .remove(b';')
    .remove(b'=')
    .remove(b':')
    .remove(b'@');

pub(super) fn encode_url_path_segment(segment: &str) -> String {
    utf8_percent_encode(segment, PATH_SEGMENT).to_string()
}

/// `HttpUtils.encodeUrlPath`：按 `/` 分段编码。
pub(super) fn encode_url_path(path: &str) -> String {
    path.split('/')
        .map(encode_url_path_segment)
        .collect::<Vec<_>>()
        .join("/")
}

/// `HttpUtils.decodeUrlPath`：`+` 保持原样（不当作空格），其余按 UTF-8 百分号解码；`%` 转义不完整时报错
/// （Java `URLDecoder` 抛 `IllegalArgumentException`）。
pub(super) fn decode_url_path(path: &str) -> Result<String> {
    check_escapes(path)?;
    Ok(percent_decode_str(path).decode_utf8_lossy().into_owned())
}

/// 文件 URL 无法解析（按系统异常）：固定文案，不带原 URL。前端直传后登记的地址可能带预签名查询串或
/// 用户信息，系统异常会写进应用日志与 API 错误日志。
fn url_unparsable() -> Error {
    Error::internal("文件 URL 无法解析")
}

/// `HttpUtils.removeUrlQuery`：不含 `?` 时原样返回；否则按 hutool `UrlBuilder` 重新拼出
/// `协议://主机[:端口]路径`：协议转小写，用户信息、查询串与片段去掉，路径逐段先解码（`+` 保持字面）再按路径段
/// 编码。没有协议的相对地址 Java 退回 `new File(url).toURI()`（拼上进程的工作目录），这里同样拼工作目录后按
/// `file:` 输出。无法解析的地址（控制字符、不完整的 IPv6 字面量、端口不是数字、`%` 转义不完整）报系统异常。
pub(super) fn remove_url_query(url: String) -> Result<String> {
    if !url.contains('?') {
        return Ok(url);
    }
    let text = url.trim();
    if text.chars().any(|c| c < ' ' || c == '\u{7f}') {
        return Err(url_unparsable());
    }
    let before_fragment = text.split_once('#').map_or(text, |(head, _)| head);
    let before_query = before_fragment
        .split_once('?')
        .map_or(before_fragment, |(head, _)| head);
    let Some((scheme, rest)) = split_scheme(before_query)? else {
        // 相对地址：原文（含查询串）拼在工作目录之后
        let cwd = std::env::current_dir().map_err(|_| url_unparsable())?;
        let joined = normalize_joined(&cwd.to_string_lossy(), &url);
        return Ok(format!("file:{}", rebuild_path(&joined)));
    };
    let mut result = scheme.to_ascii_lowercase();
    result.push(':');
    if !rest.starts_with('/') {
        // 不透明地址（如 `mailto:`）：没有主机，路径是 `/` 加原文
        result.push_str(&rebuild_path(&format!("/{rest}")));
        return Ok(result);
    }
    let (host, path) = match rest.strip_prefix("//") {
        Some(authority_and_path) => {
            let (authority, path) = authority_and_path.split_at(
                authority_and_path
                    .find('/')
                    .unwrap_or(authority_and_path.len()),
            );
            (parse_host(authority)?, path)
        }
        None => ("", rest),
    };
    check_escapes(path)?;
    result.push_str("//");
    result.push_str(host);
    result.push_str(&rebuild_path(path));
    Ok(result)
}

/// 取出 `scheme:` 之后的部分；没有合法协议返回 `None`。第一段含冒号又不是协议时无法解析（同 Go `net/url`）。
fn split_scheme(text: &str) -> Result<Option<(&str, &str)>> {
    let Some(colon) = text.find(':') else {
        return Ok(None);
    };
    let scheme = &text[..colon];
    let valid = scheme
        .chars()
        .next()
        .is_some_and(|c| c.is_ascii_alphabetic())
        && scheme
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '+' | '-' | '.'));
    if valid {
        return Ok(Some((scheme, &text[colon + 1..])));
    }
    if colon == 0 || !scheme.contains('/') {
        return Err(url_unparsable());
    }
    Ok(None)
}

/// 主机（含 `[..]` 形式的 IPv6 字面量与端口），丢弃用户信息；端口必须是数字。
fn parse_host(authority: &str) -> Result<&str> {
    let host = authority
        .rsplit_once('@')
        .map_or(authority, |(_, host)| host);
    if host.chars().any(|c| {
        c.is_whitespace() || matches!(c, '"' | '<' | '>' | '\\' | '^' | '`' | '{' | '|' | '}')
    }) {
        return Err(url_unparsable());
    }
    let port = if host.starts_with('[') {
        let end = host.find(']').ok_or_else(url_unparsable)?;
        &host[end + 1..]
    } else {
        host.rfind(':').map_or("", |index| &host[index..])
    };
    if port.is_empty() || (port.starts_with(':') && port[1..].bytes().all(|b| b.is_ascii_digit())) {
        Ok(host)
    } else {
        Err(url_unparsable())
    }
}

/// `%` 之后必须是两位十六进制数字。
fn check_escapes(path: &str) -> Result<()> {
    let bytes = path.as_bytes();
    for (index, byte) in bytes.iter().enumerate() {
        if *byte == b'%'
            && !(bytes.get(index + 1).is_some_and(u8::is_ascii_hexdigit)
                && bytes.get(index + 2).is_some_and(u8::is_ascii_hexdigit))
        {
            return Err(url_unparsable());
        }
    }
    Ok(())
}

/// hutool `UrlPath`：按 `/` 切段（保留空段与结尾的 `/`），每段解码（`+` 保持字面）后按路径段重新编码。
fn rebuild_path(path: &str) -> String {
    path.split('/')
        .map(|segment| encode_url_path_segment(&percent_decode_str(segment).decode_utf8_lossy()))
        .collect::<Vec<_>>()
        .join("/")
}

/// `filepath.Join(dir, relative)`：词法规范化（去 `.`、折叠 `..` 与重复的 `/`）。
fn normalize_joined(dir: &str, relative: &str) -> String {
    let mut parts: Vec<&str> = Vec::new();
    for part in dir.split('/').chain(relative.split('/')) {
        match part {
            "" | "." => {}
            ".." => {
                parts.pop();
            }
            other => parts.push(other),
        }
    }
    format!("/{}", parts.join("/"))
}

#[cfg(test)]
mod tests {
    use super::super::filetype::tests::case_files;
    use super::*;

    #[test]
    fn path_validation() {
        for valid in ["a.jpg", "a/b/c.png", "20260101/中文 文件.txt"] {
            assert!(validate_path(valid).is_ok(), "{valid}");
        }
        for invalid in [
            "", "/a", "\\a", "a\\b", "C:/a", "a//b", "a/./b", "../a", "a/", "a\0b",
        ] {
            assert!(validate_path(invalid).is_err(), "{invalid:?}");
        }
        assert!(validate_file_name(Some("a/b.jpg".into())).is_err());
        assert_eq!(
            validate_file_name(Some(String::new())).unwrap(),
            Some(String::new())
        );
        assert!(
            is_directory_valid(None)
                && is_directory_valid(Some(""))
                && !is_directory_valid(Some("../x"))
        );
    }

    #[test]
    fn encoding_round_trip() {
        let path = "dir/中文 a+b%.jpg";
        let encoded = encode_url_path(path);
        assert_eq!(encoded, "dir/%E4%B8%AD%E6%96%87%20a+b%25.jpg");
        assert_eq!(decode_url_path(&encoded).unwrap(), path);
    }

    /// 每行是 `[用例种类, 输入, Java 实跑结果]`。
    #[test]
    fn path_functions_match_java() {
        let files = case_files();
        let text = str::from_utf8(&files["java_probe.jsonl"]).unwrap();
        let valid = |valid: bool| if valid { "OK" } else { "INVALID" }.to_owned();
        let mut compared = 0;
        for line in text.lines() {
            let case: Vec<serde_json::Value> = serde_json::from_str(line).unwrap();
            let [Some(kind), Some(input), Some(expected)] =
                [0, 1, 2].map(|index| case.get(index).and_then(|value| value.as_str()))
            else {
                continue;
            };
            let actual = match kind {
                "extName" => ext_name(input).to_owned(),
                "getName" => file_name(input).to_owned(),
                "encodeSegment" => encode_url_path_segment(input),
                "encodePath" => encode_url_path(input),
                "decodePath" => decode_url_path(input)
                    .unwrap_or_else(|_| "ERR IllegalArgumentException".to_owned()),
                "validPath" => valid(validate_path(input).is_ok()),
                "validDir" => valid(is_directory_valid(Some(input))),
                "validFileName" => valid(validate_file_name(Some(input.to_owned())).is_ok()),
                _ => continue,
            };
            assert_eq!(actual, expected, "{kind} {input:?}");
            compared += 1;
        }
        assert_eq!(compared, 336);
    }

    /// 期望取自 Java `HttpUtils.removeUrlQuery`（hutool 5.8.48）的实跑结果，
    /// 见 `go/internal/infra/file/testdata/java_probe.jsonl`。
    #[test]
    fn remove_query_follows_hutool_url_builder() {
        for (input, expected) in [
            ("http://a.com/b.png", "http://a.com/b.png"),
            ("http://a.com/b.png?x=1", "http://a.com/b.png"),
            ("http://a.com/b.png?x=1#f", "http://a.com/b.png"),
            (
                "https://a.com:8443/b/c.png?sig=1",
                "https://a.com:8443/b/c.png",
            ),
            ("http://a.com?x=1", "http://a.com"),
            ("http://a.com/?x=1", "http://a.com/"),
            ("http://user:pw@a.com/b?x=1", "http://a.com/b"),
            (
                "http://a.com/%E4%B8%AD.png?x=1",
                "http://a.com/%E4%B8%AD.png",
            ),
            (
                "http://a.com/中文.png?x=1",
                "http://a.com/%E4%B8%AD%E6%96%87.png",
            ),
            ("http://a.com/a b.png?x=1", "http://a.com/a%20b.png"),
            ("http://a.com/a%20b.png?x=1", "http://a.com/a%20b.png"),
            ("http://a.com/a+b.png?x=1", "http://a.com/a+b.png"),
            ("http://a.com/a%2Fb.png?x=1", "http://a.com/a%2Fb.png"),
            ("ftp://a.com/x?y", "ftp://a.com/x"),
            ("http://a.com/x/?y=1", "http://a.com/x/"),
            ("http://a.com//x?y=1", "http://a.com//x"),
            ("HTTP://A.COM/X?y=1", "http://A.COM/X"),
            ("http://a.com/x#f?y", "http://a.com/x"),
            ("http://[::1]:80/x?y=1", "http://[::1]:80/x"),
            ("http://a.com/x;p=1?y=1", "http://a.com/x;p=1"),
            ("http://a.com/~x?y", "http://a.com/~x"),
            ("http://a.com/x%7E?y", "http://a.com/x~"),
            ("http://a.com/a%25b?y", "http://a.com/a%25b"),
            ("http://a.com:80/x?y", "http://a.com:80/x"),
            ("http://a.com/x?", "http://a.com/x"),
            ("mailto:a@b.com?x=1", "mailto:/a@b.com"),
            ("http://a.com/a'b?x", "http://a.com/a'b"),
        ] {
            assert_eq!(remove_url_query(input.into()).unwrap(), expected, "{input}");
        }
        // 没有查询串时原样返回，不做任何解析
        assert_eq!(
            remove_url_query("not a url #x".into()).unwrap(),
            "not a url #x"
        );
        // 无法解析：系统异常，文案固定、不带原地址
        for input in [
            "https://[::1/a.png?sig=secret",
            "http://cdn.example/a\u{1}.png?x=1",
            "http://a.com:x/y?z",
            "http://a.com/a%zz?z",
        ] {
            let error = remove_url_query(input.into()).unwrap_err();
            assert_eq!(error.to_string(), "文件 URL 无法解析", "{input}");
        }
    }
}
