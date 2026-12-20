//! 路径校验与 URL 编解码，对应 Java `FilePathUtils`、`HttpUtils` 的相关方法。

use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, percent_decode_str, utf8_percent_encode};
use yudao_framework::{Error, Result};

use crate::enums::error_code::FILE_PATH_INVALID;

/// 不能是绝对路径、不能含反斜杠或空字符、不能是盘符路径、不能有空段、`.`、`..`。
fn is_path_valid(path: &str) -> bool {
    if path.starts_with('/') || path.starts_with('\\') {
        return false;
    }
    if path.contains('\\') || path.contains('\0') {
        return false;
    }
    let mut chars = path.chars();
    if let (Some(first), Some(':')) = (chars.next(), chars.next())
        && first.is_alphabetic()
    {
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

/// Hutool `FileUtil.extName`：最后一个 `.` 之后；含路径分隔符时为空。
pub(super) fn ext_name(name: &str) -> &str {
    match name.rfind('.') {
        Some(index) => {
            let ext = &name[index + 1..];
            if ext.contains('/') || ext.contains('\\') {
                ""
            } else {
                ext
            }
        }
        None => "",
    }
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

/// `HttpUtils.decodeUrlPath`：`+` 保持原样（不当作空格），其余按 UTF-8 百分号解码。
pub(super) fn decode_url_path(path: &str) -> String {
    percent_decode_str(path).decode_utf8_lossy().into_owned()
}

/// `HttpUtils.removeUrlQuery`：去掉查询参数和片段。
pub(super) fn remove_url_query(url: String) -> String {
    if !url.contains('?') {
        return url;
    }
    let end = url.find(['?', '#']).unwrap_or(url.len());
    url[..end].to_owned()
}

#[cfg(test)]
mod tests {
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
        assert_eq!(decode_url_path(&encoded), path);
        assert_eq!(
            remove_url_query("http://x/a.jpg?sign=1#f".into()),
            "http://x/a.jpg"
        );
        assert_eq!(ext_name("a.tar.gz"), "gz");
        assert_eq!(ext_name("abc"), "");
        assert_eq!(file_name("a/b/c.png"), "c.png");
    }
}
