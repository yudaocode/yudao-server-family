//! multipart 正文的切分，规则同 Tomcat 10.1 的 `MultipartStream`、`FileItemIteratorImpl` 与 `ParameterParser`。
//!
//! - 部件之间按「换行 + `--` + 边界」切分。边界之后不是换行就算正文结束，不论是 `--`、别的字符还是没有内容；
//! - 部件头没有结束、部件内容之后没有边界时报错；
//! - 没有冒号的部件头行忽略，以空格或制表符开头的行接在上一行之后；
//! - 没有 `name` 或不是 `form-data` 的部件跳过；`Content-Type: multipart/mixed` 的部件是一组同名文件。

use std::ops::Range;

use crate::common::util::str::{decode_utf8, is_java_whitespace, trim_space_and_c0_controls};

/// Tomcat Connector 默认的部件数、部件头大小上限（`maxPartCount`、`maxPartHeaderSize`）。
const MAX_PARTS: usize = 50;
const MAX_PART_HEADER_SIZE: usize = 512;

/// 单个部件的内容上限，对应 Java `spring.servlet.multipart.max-file-size`。
const MAX_PART_SIZE: usize = 16 * 1024 * 1024;

#[derive(Debug, PartialEq)]
pub(super) enum Failure {
    TooLarge,
    Malformed(&'static str),
}

#[derive(Debug)]
pub(super) struct RawPart {
    pub name: String,
    /// `Content-Disposition` 原文。
    pub disposition: String,
    /// `Content-Disposition` 有 `filename` 参数，Tomcat 不把它当请求参数。
    pub has_filename: bool,
    /// 内容在正文里的位置。
    pub content: Range<usize>,
}

pub(super) fn split(content_type: &[u8], body: &[u8]) -> Result<Vec<RawPart>, Failure> {
    // Tomcat 按 ISO-8859-1 读请求头，再按 ISO-8859-1 取边界的字节
    let content_type: String = content_type.iter().map(|byte| char::from(*byte)).collect();
    let outer = delimiter(&content_type)?;
    let mut inner: Option<(String, Vec<u8>)> = None;
    let mut parts = Vec::new();
    let mut at = 0;
    loop {
        let (boundary, field) = match &inner {
            Some((name, boundary)) => (boundary, Some(name)),
            None => (&outer, None),
        };
        match next_boundary(body, &mut at, boundary) {
            Next::Part => {}
            Next::End if inner.take().is_some() => continue,
            Next::Eof if inner.is_some() => return Err(Failure::Malformed("内层边界之后没有内容")),
            Next::End | Next::Eof => return Ok(parts),
        }
        let headers = read_headers(body, &mut at)?;
        let header = |name: &str| {
            headers
                .iter()
                .find(|(key, _)| key.eq_ignore_ascii_case(name))
                .map(|(_, value)| value.as_str())
        };
        let disposition = header("Content-Disposition").unwrap_or_default();
        let kind = disposition.to_lowercase();
        let has_filename = (kind.starts_with("form-data") || kind.starts_with("attachment"))
            && parameter(disposition, ';', "filename").is_some();
        let name = match field {
            Some(name) => has_filename.then(|| name.clone()),
            None if kind.starts_with("form-data") => parameter(disposition, ';', "name").flatten(),
            None => None,
        };
        let rest = &body[at..];
        let size = find(rest, boundary);
        let Some(name) = name else {
            at += size.ok_or(Failure::Malformed("部件内容之后没有边界"))?;
            continue;
        };
        if let Some(content_type) = header("Content-Type").filter(|value| {
            inner.is_none() && value.to_ascii_lowercase().starts_with("multipart/mixed")
        }) {
            let boundary = delimiter(content_type)?;
            if boundary.len() != outer.len() {
                return Err(Failure::Malformed("内外层边界的长度不同"));
            }
            inner = Some((name, boundary));
            continue;
        }
        let declared = header("Content-Length").and_then(|value| value.parse::<i64>().ok());
        // 找不到边界时，Tomcat 读到只剩一个边界的长度才报错，在此之前先检查大小
        let read = size.unwrap_or(rest.len().saturating_sub(boundary.len()));
        if declared.is_some_and(|size| size > MAX_PART_SIZE as i64)
            || parts.len() == MAX_PARTS
            || read > MAX_PART_SIZE
        {
            return Err(Failure::TooLarge);
        }
        let end = at + size.ok_or(Failure::Malformed("部件内容之后没有边界"))?;
        parts.push(RawPart {
            name,
            disposition: disposition.to_owned(),
            has_filename,
            content: at..end,
        });
        at = end;
    }
}

/// `Content-Type` 里的边界，带前面的换行与 `--`。
fn delimiter(content_type: &str) -> Result<Vec<u8>, Failure> {
    // 分隔符取 `;` 与 `,` 中先出现的一个
    let separator = content_type
        .chars()
        .find(|c| matches!(c, ';' | ','))
        .unwrap_or(';');
    let boundary = parameter(content_type, separator, "boundary")
        .flatten()
        .ok_or(Failure::Malformed("缺少 boundary"))?;
    let mut delimiter = b"\r\n--".to_vec();
    // `String#getBytes(ISO_8859_1)`：范围外的字符变成 `?`
    delimiter.extend(boundary.chars().map(|c| u8::try_from(c).unwrap_or(b'?')));
    Ok(delimiter)
}

enum Next {
    Part,
    End,
    /// 边界之后没有内容。
    Eof,
}

/// 跳到下一个边界之后。第一个边界之前可以没有换行，所以只找 `--` 与边界。
fn next_boundary(body: &[u8], at: &mut usize, delimiter: &[u8]) -> Next {
    let Some(skipped) = find(&body[*at..], &delimiter[2..]) else {
        // Tomcat 的缓冲区里留下最后一个边界长度的内容，回到外层后从这里接着找
        *at = body.len() - delimiter.len().min(body.len() - *at);
        return Next::End;
    };
    *at += skipped + delimiter.len() - 2;
    let (next, read) = match &body[*at..] {
        [b'\n', ..] => (Next::Part, 1),
        [b'\r', b'\n', ..] => (Next::Part, 2),
        [_, _, ..] => (Next::End, 2),
        rest => (Next::Eof, rest.len()),
    };
    *at += read;
    next
}

/// 读到空行为止，大小按原始字节计，含结尾的空行。
fn read_headers(body: &[u8], at: &mut usize) -> Result<Vec<(String, String)>, Failure> {
    let start = *at;
    let mut matched = 0;
    while matched < 4 {
        let byte = *body.get(*at).ok_or(Failure::Malformed("部件头没有结束"))?;
        *at += 1;
        if *at - start > MAX_PART_HEADER_SIZE {
            return Err(Failure::TooLarge);
        }
        // 不相符时从头匹配，不回看当前字节
        matched = if byte == b"\r\n\r\n"[matched] {
            matched + 1
        } else {
            0
        };
    }
    let text = decode_utf8(&body[start..*at]);
    let mut lines: Vec<String> = Vec::new();
    for line in text.split("\r\n").take_while(|line| !line.is_empty()) {
        match lines.last_mut() {
            Some(last) if line.starts_with([' ', '\t']) => {
                last.push(' ');
                last.push_str(line.trim_start_matches([' ', '\t']));
            }
            _ => lines.push(line.to_owned()),
        }
    }
    Ok(lines
        .iter()
        .filter_map(|line| line.split_once(':'))
        .map(|(name, value)| {
            (
                trim_space_and_c0_controls(name).to_owned(),
                trim_space_and_c0_controls(value).to_owned(),
            )
        })
        .collect())
}

/// 参数的值，重名取最后一个，双引号里的分隔符不切分。没有这个参数时为 `None`，有参数没有值时为 `Some(None)`。
fn parameter(text: &str, separator: char, key: &str) -> Option<Option<String>> {
    let mut found = None;
    let mut rest = text;
    while !rest.is_empty() {
        let end = rest.find(['=', separator]).unwrap_or(rest.len());
        let name = rest[..end].trim_matches(is_java_whitespace);
        rest = &rest[end..];
        let mut value = None;
        if let Some(after) = rest.strip_prefix('=') {
            let (mut quoted, mut escaped) = (false, false);
            let end = after
                .find(|c| {
                    if !quoted && c == separator {
                        return true;
                    }
                    quoted ^= c == '"' && !escaped;
                    escaped = c == '\\' && !escaped;
                    false
                })
                .unwrap_or(after.len());
            let token = after[..end].trim_matches(is_java_whitespace);
            let token = token
                .strip_prefix('"')
                .and_then(|token| token.strip_suffix('"'))
                .unwrap_or(token);
            value = (!token.is_empty()).then(|| trim_space_and_c0_controls(token).to_owned());
            rest = &after[end..];
        }
        rest = rest.strip_prefix(separator).unwrap_or(rest);
        if name
            .strip_suffix('*')
            .unwrap_or(name)
            .eq_ignore_ascii_case(key)
        {
            found = Some(value);
        }
    }
    found
}

fn find(content: &[u8], needle: &[u8]) -> Option<usize> {
    content
        .windows(needle.len())
        .position(|window| window[0] == needle[0] && window == needle)
}
