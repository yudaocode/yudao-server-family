//! 文件类型识别，对应 Java `FileTypeUtils`（Apache Tika）与 `FileServiceImpl` 的类型白名单。
//!
//! Tika 的识别用 `infer`（魔数）+ 少量文本标记嗅探 + `mime_guess`（文件名）近似，类型名按 Tika 归一；
//! 差异见 rust/AGENTS.md「与 Java 的差异」。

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

/// 把 `infer` / `mime_guess` 的类型名换成 Tika 的规范名。
fn normalize(mime: &str) -> &str {
    match mime {
        "application/vnd.rar" | "application/x-rar" => "application/x-rar-compressed",
        "audio/x-wav" | "audio/wav" | "audio/wave" => "audio/vnd.wave",
        "image/x-icon" => "image/vnd.microsoft.icon",
        "audio/aac" => "audio/x-aac",
        "audio/m4a" | "audio/x-m4a" => "audio/mp4",
        "audio/flac" => "audio/x-flac",
        "text/xml" => "application/xml",
        "application/x-gzip" => "application/gzip",
        "application/x-zip-compressed" => "application/zip",
        "video/x-ms-asf" | "audio/x-ms-asf" => "video/x-ms-wmv",
        "application/vnd.ms-outlook-msg" => "application/vnd.ms-outlook",
        "text/x-markdown" => "text/markdown",
        other => other,
    }
}

/// 按文件名识别；没有或未知后缀时为 `application/octet-stream`（Tika `detectByName`）。
pub(super) fn detect_by_name(name: Option<&str>) -> String {
    let Some(name) = name.filter(|name| !name.trim().is_empty()) else {
        return OCTET_STREAM.to_owned();
    };
    let ext = ext_name(name).to_ascii_lowercase();
    let guessed = match ext.as_str() {
        "" => None,
        "md" | "markdown" => Some("text/markdown"),
        "eml" => Some("message/rfc822"),
        "msg" => Some("application/vnd.ms-outlook"),
        "mkv" => Some("video/x-matroska"),
        "wma" => Some("audio/x-ms-wma"),
        "wmv" => Some("video/x-ms-wmv"),
        "opus" => Some("audio/opus"),
        "amr" => Some("audio/amr"),
        "heic" => Some("image/heic"),
        "heif" => Some("image/heif"),
        "avif" => Some("image/avif"),
        _ => mime_guess::from_ext(&ext).first_raw(),
    };
    normalize(guessed.unwrap_or(OCTET_STREAM)).to_owned()
}

/// 文本里的 HTML / SVG / XML 标记，对应 Tika 的魔数规则。
fn sniff_markup(head: &[u8]) -> Option<&'static str> {
    let text = String::from_utf8_lossy(&head[..head.len().min(1024)]);
    let lower = text
        .trim_start_matches('\u{feff}')
        .trim_start()
        .to_ascii_lowercase();
    if lower.starts_with("<svg") || (lower.starts_with("<?xml") && lower.contains("<svg")) {
        return Some("image/svg+xml");
    }
    if lower.starts_with("<!doctype html") || lower.starts_with("<html") || lower.contains("<html")
    {
        return Some("text/html");
    }
    if lower.starts_with("<?xml") {
        return Some("application/xml");
    }
    None
}

/// 看起来像文本：UTF-8 且没有 NUL 等控制字符。
fn looks_like_text(head: &[u8]) -> bool {
    let sample = &head[..head.len().min(8192)];
    let text = match std::str::from_utf8(sample) {
        Ok(text) => text,
        // 截断在多字节字符中间
        Err(error) if error.error_len().is_none() => {
            std::str::from_utf8(&sample[..error.valid_up_to()]).unwrap_or_default()
        }
        Err(_) => return false,
    };
    !text
        .chars()
        .any(|ch| ch.is_control() && !matches!(ch, '\n' | '\r' | '\t' | '\u{c}'))
}

/// 文本内容下，文件名给出的类型是否是 `text/plain` 的细分（Tika 会采用文件名的类型）。
fn is_text_specialization(mime: &str) -> bool {
    mime.starts_with("text/")
        || mime.ends_with("json")
        || mime.ends_with("xml")
        || mime == "message/rfc822"
}

/// 按内容（及可选的文件名）识别，对应 Tika `detect(data[, name])`。
pub(super) fn detect(head: &[u8], name: Option<&str>) -> String {
    if let Some(kind) = infer::get(head) {
        return normalize(kind.mime_type()).to_owned();
    }
    if let Some(markup) = sniff_markup(head) {
        return markup.to_owned();
    }
    let by_name = detect_by_name(name);
    if looks_like_text(head) && !head.is_empty() {
        if is_text_specialization(&by_name) {
            return by_name;
        }
        return "text/plain".to_owned();
    }
    by_name
}

/// Tika `MimeType.getExtension`，带前导 `.`。
pub(super) fn extension(mime: &str) -> Option<String> {
    let ext = match mime {
        "image/jpeg" => "jpg",
        "image/vnd.microsoft.icon" => "ico",
        "image/svg+xml" => "svg",
        "image/tiff" => "tiff",
        "text/plain" => "txt",
        "text/markdown" => "md",
        "text/html" => "html",
        "application/xml" => "xml",
        "message/rfc822" => "eml",
        "application/vnd.ms-outlook" => "msg",
        "application/x-rar-compressed" => "rar",
        "application/gzip" => "gz",
        "audio/mpeg" => "mp3",
        "audio/vnd.wave" => "wav",
        "audio/vorbis" | "audio/ogg" => "ogg",
        "audio/mp4" => "m4a",
        "audio/x-aac" => "aac",
        "audio/x-flac" => "flac",
        "video/quicktime" => "mov",
        "video/x-msvideo" => "avi",
        "application/x-matroska" | "video/x-matroska" => "mkv",
        OCTET_STREAM => return None,
        other => mime_guess::get_mime_extensions_str(other)?.first()?,
    };
    Some(format!(".{ext}"))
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
pub(super) fn attachment_headers(head: &[u8], filename: &str) -> (String, String, bool) {
    let mut mime = detect(head, Some(filename));
    let content_mime = detect(head, None);
    if !is_scriptable(&mime) && is_scriptable(&content_mime) {
        mime = content_mime;
    }
    let scriptable = is_scriptable(&mime);
    let disposition_type = if is_image(Some(&mime)) && !scriptable {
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
            _ => result.push('_'),
        }
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    const PNG: &[u8] = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR";

    #[test]
    fn detection() {
        assert_eq!(detect(PNG, Some("a.png")), "image/png");
        assert_eq!(detect(PNG, Some("a.jpg")), "image/png");
        assert_eq!(detect(b"a,b\n1,2\n", Some("a.csv")), "text/csv");
        assert_eq!(detect(b"hello", Some("a.png")), "text/plain");
        assert_eq!(detect(b"hello", None), "text/plain");
        assert_eq!(
            detect(b"<svg xmlns='x'></svg>", Some("a.png")),
            "image/svg+xml"
        );
        assert_eq!(detect(&[0, 1, 2, 3], Some("fw.bin")), OCTET_STREAM);
        assert_eq!(detect_by_name(Some("a.ico")), "image/vnd.microsoft.icon");
        assert_eq!(detect_by_name(Some("noext")), OCTET_STREAM);
        assert_eq!(extension("image/png").as_deref(), Some(".png"));
        assert_eq!(extension("image/jpeg").as_deref(), Some(".jpg"));
    }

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
        let (mime, disposition, sandbox) = attachment_headers(PNG, "图.png");
        assert_eq!(mime, "image/png");
        assert_eq!(
            disposition,
            "inline;filename=\"_.png\";filename*=UTF-8''%E5%9B%BE.png"
        );
        assert!(!sandbox);
        let (mime, disposition, sandbox) = attachment_headers(b"<svg></svg>", "x.png");
        assert_eq!(mime, "image/svg+xml");
        assert!(disposition.starts_with("attachment;"));
        assert!(sandbox);
    }
}
