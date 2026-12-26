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

/// `%` 之后必须是两位十六进制数字。
fn check_escapes(path: &str) -> Result<()> {
    let bytes = path.as_bytes();
    for (index, byte) in bytes.iter().enumerate() {
        if *byte == b'%'
            && !(bytes.get(index + 1).is_some_and(u8::is_ascii_hexdigit)
                && bytes.get(index + 2).is_some_and(u8::is_ascii_hexdigit))
        {
            return Err(Error::internal("URL 路径的 % 转义不完整"));
        }
    }
    Ok(())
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
}
