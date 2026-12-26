//! 文件类型识别，对应 Java `FileTypeUtils`（Apache Tika）与 `FileServiceImpl` 的类型白名单。
//!
//! 按内容识别见 [`filetype`]。

use yudao_framework::common::util::str::is_hutool_blank;

use super::filetype::{self, Content};
use super::path::{encode_url_path_segment, ext_name};

pub(super) const OCTET_STREAM: &str = "application/octet-stream";

/// Java `ALLOWED_FILE_TYPES`。
const ALLOWED_FILE_TYPES: &[&str] = &[
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/bmp",
    "image/vnd.microsoft.icon",
    "image/tiff",
    "image/avif",
    "image/heic",
    "image/heif",
    "image/svg+xml",
    "application/pdf",
    "text/plain",
    "text/csv",
    "text/markdown",
    "text/html",
    "application/xhtml+xml",
    "application/xml",
    "application/json",
    "application/epub+zip",
    "message/rfc822",
    "application/vnd.ms-outlook",
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/zip",
    "application/x-rar-compressed",
    "application/x-7z-compressed",
    "application/gzip",
    "audio/mpeg",
    "audio/vnd.wave",
    "audio/vorbis",
    "audio/ogg",
    "audio/opus",
    "audio/mp4",
    "audio/webm",
    "audio/x-aac",
    "audio/x-flac",
    "audio/amr",
    "audio/x-ms-wma",
    "video/mp4",
    "video/quicktime",
    "video/x-msvideo",
    "video/webm",
    "video/x-ms-wmv",
    "video/x-flv",
    "application/x-matroska",
    "video/x-matroska",
];

/// Java `ALLOWED_BINARY_EXTENSIONS`。
const ALLOWED_BINARY_EXTENSIONS: &[&str] = &["bin"];

/// `FileTypeUtils.getMineType(String)`：按文件名识别；空白或未知时为 `application/octet-stream`。
pub(super) fn detect_by_name(name: &str) -> &'static str {
    if name.chars().all(is_hutool_blank) {
        return OCTET_STREAM;
    }
    filetype::detect_by_name(name)
}

pub(super) fn is_image(mime: Option<&str>) -> bool {
    mime.is_some_and(|mime| mime.starts_with("image/"))
}

pub(super) fn is_scriptable(mime: &str) -> bool {
    let lower = mime.to_ascii_lowercase();
    lower.contains("svg") || lower.contains("html") || lower.ends_with("xml")
}

fn is_allowed_binary_file(mime: Option<&str>, name: &str) -> bool {
    if mime != Some(OCTET_STREAM) {
        return false;
    }
    let ext = ext_name(name);
    !ext.is_empty() && ALLOWED_BINARY_EXTENSIONS.contains(&ext.to_ascii_lowercase().as_str())
}

pub(super) fn is_allowed_file_type(mime: &str, name: &str) -> bool {
    ALLOWED_FILE_TYPES.contains(&mime) || is_allowed_binary_file(Some(mime), name)
}

/// `validateContentType`：类型在白名单；图片与 `.bin` 的内容类型必须和后缀类型一致。
pub(super) fn is_content_type_allowed(mime: &str, name: &str, name_type: Option<&str>) -> bool {
    if !is_allowed_file_type(mime, name) {
        return false;
    }
    !((is_image(name_type) || is_allowed_binary_file(name_type, name)) && name_type != Some(mime))
}

/// 下载响应头：`(Content-Type, Content-Disposition, 是否加 CSP sandbox)`，对应 `writeAttachment`。
pub(super) fn attachment_headers(
    content: &Content,
    filename: &str,
) -> (&'static str, String, bool) {
    let mut mime = content.detect(Some(filename));
    let content_mime = content.detect(None);
    if !is_scriptable(mime) && is_scriptable(content_mime) {
        mime = content_mime;
    }
    let scriptable = is_scriptable(mime);
    let disposition_type = if is_image(Some(mime)) && !scriptable {
        "inline"
    } else {
        "attachment"
    };
    let disposition = format!(
        "{disposition_type};filename=\"{}\";filename*=UTF-8''{}",
        fallback_filename(filename),
        encode_url_path_segment(filename)
    );
    (mime, disposition, scriptable)
}

/// CharacterEncodingFilter 已有 charset 参数时不会再次追加 UTF-8。
pub(super) fn response_content_type(mime: &str) -> String {
    if mime.to_ascii_lowercase().contains("charset=") {
        mime.to_owned()
    } else {
        format!("{mime};charset=UTF-8")
    }
}

/// `buildFallbackFilename`：按 UTF-16 字符逐个替换，增补平面的字符是两个 `_`。
fn fallback_filename(filename: &str) -> String {
    if filename.is_empty() {
        return "download".to_owned();
    }
    let mut result = String::with_capacity(filename.len());
    for ch in filename.chars() {
        match ch {
            '"' | '\\' => {
                result.push('\\');
                result.push(ch);
            }
            ' '..='~' => result.push(ch),
            _ => result.extend(std::iter::repeat_n('_', ch.len_utf16())),
        }
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    const PNG: &[u8] = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR";

    #[test]
    fn content_type_rules() {
        assert!(is_content_type_allowed(
            "image/png",
            "a.png",
            Some("image/png")
        ));
        assert!(!is_content_type_allowed(
            "image/png",
            "a.jpg",
            Some("image/jpeg")
        ));
        assert!(!is_content_type_allowed(
            "application/x-msdownload",
            "a.exe",
            None
        ));
        assert!(is_content_type_allowed(
            OCTET_STREAM,
            "fw.bin",
            Some(OCTET_STREAM)
        ));
        assert!(!is_content_type_allowed(
            "text/plain",
            "fw.bin",
            Some(OCTET_STREAM)
        ));
    }

    #[test]
    fn headers() {
        let (mime, disposition, sandbox) = attachment_headers(&Content::new(PNG), "图.png");
        assert_eq!(mime, "image/png");
        assert_eq!(
            disposition,
            "inline;filename=\"_.png\";filename*=UTF-8''%E5%9B%BE.png"
        );
        assert!(!sandbox);
        assert_eq!(fallback_filename("图😀.png"), "___.png");
        let svg = br#"<svg xmlns="http://www.w3.org/2000/svg"/>"#;
        let (mime, disposition, sandbox) = attachment_headers(&Content::new(svg), "x.png");
        assert_eq!(mime, "image/svg+xml");
        assert!(disposition.starts_with("attachment;"));
        assert!(sandbox);
        assert_eq!(
            response_content_type("image/png"),
            "image/png;charset=UTF-8"
        );
        assert_eq!(
            response_content_type("image/x-os2-graphics; charset=binary"),
            "image/x-os2-graphics; charset=binary"
        );
    }
}
