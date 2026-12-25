//! 按流读取上传的 multipart 请求，上限以及缺少部件与格式错误的区分同 Tomcat 与 Spring
//! `StandardServletMultipartResolver`。

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use axum::body::Body;
use axum::extract::{FromRequest, Multipart, Request};
use axum::http::HeaderValue;
use axum::http::header::{CONTENT_DISPOSITION, CONTENT_TYPE};
use futures_util::StreamExt;

use super::form::{
    MAX_FORM_SIZE, MAX_PART_HEADER_SIZE, MAX_PARTS, disposition_parts, part_header_size,
    upload_too_large,
};
use crate::common::exception::{Error, Result};
use crate::web::multipart_error;

/// 单个部件的内容上限，对应 Java `spring.servlet.multipart.max-file-size`。
const MAX_PART_SIZE: usize = 16 * 1024 * 1024;

/// 读完的表单部件。
pub struct Part {
    pub name: String,
    /// `Content-Disposition` 原文。
    pub disposition: String,
    /// `Content-Disposition` 带 `filename` 或 `filename*`，值可以为空。
    pub is_file: bool,
    pub content: Vec<u8>,
}

impl Part {
    /// 文本字段的值。同 Tomcat，不看部件自己声明的字符集，一律按 UTF-8 解码。
    pub fn text(&self) -> String {
        String::from_utf8_lossy(&self.content).into_owned()
    }
}

/// `multipart/*` 请求的部件。部件头、部件数、单个部件、文本字段合计超过上限时报「上传文件过大」；格式错误（部件截断、
/// 缺少 boundary、`Content-Disposition` 的参数没有等号）按系统异常返回，对应 Java `MultipartException`；正文里没有出现
/// 边界时视为没有部件，由调用方按缺少文件处理。
pub struct MultipartReader {
    parts: Multipart,
    /// 正文里出现过边界。解析库对「没有边界」与「部件头被截断」报同一个错误，由这里区分。
    boundary_seen: Arc<AtomicBool>,
    count: usize,
    text_size: usize,
    /// 有 `Content-Disposition` 的参数没有等号。Tomcat 先检查完全部上限，Spring 再解析这个头，所以读完才报错。
    invalid_disposition: bool,
}

impl MultipartReader {
    /// 不是 `multipart/*` 时返回 `None`。
    pub async fn open(mut request: Request) -> Result<Option<Self>> {
        let content_type = request
            .headers()
            .get(CONTENT_TYPE)
            .map(|value| String::from_utf8_lossy(value.as_bytes()).into_owned())
            .unwrap_or_default();
        let params = disposition_parts(&content_type);
        if !params[0].to_ascii_lowercase().starts_with("multipart/") {
            return Ok(None);
        }
        let boundary = params
            .iter()
            .skip(1)
            .filter_map(|param| param.split_once('='))
            .find(|(name, _)| name.trim().eq_ignore_ascii_case("boundary"))
            .map(|(_, value)| format!("--{}", value.trim().trim_matches('"')))
            .ok_or_else(|| Error::internal("multipart 请求缺少 boundary"))?;
        // Spring 对 `multipart/` 开头的类型都按表单解析，解析库只认 `multipart/form-data`
        let content_type = format!("multipart/form-data; {}", params[1..].join("; "));
        request.headers_mut().insert(
            CONTENT_TYPE,
            HeaderValue::from_str(&content_type).map_err(Error::internal)?,
        );
        let boundary_seen = Arc::new(AtomicBool::new(false));
        let request = request.map(|body| {
            let seen = boundary_seen.clone();
            let mut tail = Vec::new();
            Body::from_stream(body.into_data_stream().inspect(move |chunk| {
                let Ok(chunk) = chunk else { return };
                if seen.load(Ordering::Relaxed) {
                    return;
                }
                // 边界可能跨两个数据块，保留末尾不足一个边界的字节
                tail.extend_from_slice(chunk);
                if tail
                    .windows(boundary.len())
                    .any(|window| window == boundary.as_bytes())
                {
                    seen.store(true, Ordering::Relaxed);
                    tail = Vec::new();
                } else {
                    tail.drain(..tail.len().saturating_sub(boundary.len() - 1));
                }
            }))
        });
        let parts = Multipart::from_request(request, &())
            .await
            .map_err(Error::internal)?;
        Ok(Some(Self {
            parts,
            boundary_seen,
            count: 0,
            text_size: 0,
            invalid_disposition: false,
        }))
    }

    /// 下一个有 `name` 的 `form-data` 部件，读入全部内容。其它部件跳过，只检查部件头大小。
    pub async fn next_part(&mut self) -> Result<Option<Part>> {
        loop {
            let mut field = match self.parts.next_field().await {
                Ok(Some(field)) => field,
                Ok(None) => break,
                Err(error) => {
                    let error = multipart_error(error.status(), error);
                    if matches!(error, Error::Internal(_))
                        && !self.boundary_seen.load(Ordering::Relaxed)
                    {
                        return Ok(None);
                    }
                    return Err(error);
                }
            };
            if part_header_size(field.headers()) > MAX_PART_HEADER_SIZE {
                return Err(upload_too_large());
            }
            let disposition = field
                .headers()
                .get(CONTENT_DISPOSITION)
                .map(|value| String::from_utf8_lossy(value.as_bytes()).into_owned())
                .unwrap_or_default();
            let params = disposition_parts(&disposition);
            let Some(name) = field
                .name()
                .filter(|_| params[0].eq_ignore_ascii_case("form-data"))
                .map(str::to_owned)
            else {
                continue;
            };
            self.count += 1;
            if self.count > MAX_PARTS {
                return Err(upload_too_large());
            }
            let mut content = Vec::new();
            while let Some(chunk) = field
                .chunk()
                .await
                .map_err(|error| multipart_error(error.status(), error))?
            {
                if content.len() + chunk.len() > MAX_PART_SIZE {
                    return Err(upload_too_large());
                }
                content.extend_from_slice(&chunk);
            }
            let mut is_file = false;
            for param in params.iter().skip(1).filter(|param| !param.is_empty()) {
                match param.split_once('=') {
                    Some((key, _)) => {
                        is_file |= key.eq_ignore_ascii_case("filename")
                            || key.eq_ignore_ascii_case("filename*");
                    }
                    None => self.invalid_disposition = true,
                }
            }
            if !is_file {
                self.text_size += name.len() + content.len() + 2;
            }
            return Ok(Some(Part {
                name,
                disposition,
                is_file,
                content,
            }));
        }
        if self.text_size > MAX_FORM_SIZE {
            return Err(upload_too_large());
        }
        if self.invalid_disposition {
            return Err(Error::internal("Content-Disposition 的参数没有等号"));
        }
        Ok(None)
    }
}

#[cfg(test)]
mod tests {
    use axum::Router;
    use axum::body::Bytes;
    use axum::extract::DefaultBodyLimit;
    use axum::routing::post;
    use futures_util::stream;
    use tower::ServiceExt;

    use super::*;

    const FILE: &str =
        "--x\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.txt\"\r\n\r\nabc";

    /// 读完全部部件：返回部件数，或错误码。
    async fn read(request: Request) -> std::result::Result<usize, i32> {
        let Some(mut parts) = MultipartReader::open(request).await.map_err(|e| e.code())? else {
            return Ok(0);
        };
        let mut count = 0;
        while parts.next_part().await.map_err(|e| e.code())?.is_some() {
            count += 1;
        }
        Ok(count)
    }

    fn request(content_type: &str, body: impl Into<Body>) -> Request {
        Request::post("/")
            .header(CONTENT_TYPE, content_type)
            .body(body.into())
            .unwrap()
    }

    /// 期望值取自固定 Java 9be291b8 的真实控制器与内嵌 Tomcat 10.1.55 对同样请求的返回。
    #[tokio::test]
    async fn broken_body_is_a_system_error() {
        const FORM: &str = "multipart/form-data; boundary=x";
        let text = "--x\r\nContent-Disposition: form-data; name=\"directory\"\r\n\r\na";
        for (body, expected) in [
            (format!("{FILE}\r\n--x--\r\n"), Ok(1)),
            (format!("{FILE}\r\n--x--"), Ok(1)),
            (format!("preamble\r\n{FILE}\r\n--x--\r\nepilogue"), Ok(1)),
            (format!("{text}\r\n{FILE}\r\n--x--\r\n"), Ok(2)),
            // 没有部件
            (String::new(), Ok(0)),
            ("hello world".to_owned(), Ok(0)),
            ("--x--\r\n".to_owned(), Ok(0)),
            (FILE.replace("--x", "--y") + "\r\n--y--\r\n", Ok(0)),
            // 格式错误
            (FILE.to_owned(), Err(500)),
            (format!("{FILE}\r\n"), Err(500)),
            (format!("{FILE}\r\n--x\r\n"), Err(500)),
            (FILE[..40].to_owned(), Err(500)),
            (text.to_owned(), Err(500)),
            (format!("{FILE}\r\n{text}"), Err(500)),
            (
                format!("{}\r\n--x--\r\n", FILE.replace("=\"a.txt\"", "")),
                Err(500),
            ),
            (
                format!("{FILE}\r\n--x--\r\n").replace("\r\n", "\n"),
                Err(500),
            ),
        ] {
            assert_eq!(
                read(request(FORM, body.clone())).await,
                expected,
                "{body:?}"
            );
        }
        let body = format!("{FILE}\r\n--x--\r\n");
        for (content_type, expected) in [
            ("Multipart/Form-Data; Boundary=\"x\"", Ok(1)),
            ("multipart/form-data", Err(500)),
            ("multipart/form-data; boundary=", Err(500)),
            ("Multipart/Mixed; charset=utf-8; boundary=\"x\"", Ok(1)),
            ("multipart/mixed", Err(500)),
            ("application/json", Ok(0)),
        ] {
            assert_eq!(
                read(request(content_type, body.clone())).await,
                expected,
                "{content_type}"
            );
        }
    }

    /// 各项上限的边界值，取自固定 Java 9be291b8 的真实控制器与内嵌 Tomcat 10.1.55（两个上传入口相同）。
    #[tokio::test]
    async fn limits_match_tomcat() {
        const FILE: &str = "form-data; name=\"file\"; filename=\"a.txt\"";
        const TEXT: &str = "form-data; name=\"t\"";
        const MB: usize = 1024 * 1024;
        let part = |disposition: &str, size: usize| {
            format!(
                "--x\r\nContent-Disposition: {disposition}\r\n\r\n{}\r\n",
                "a".repeat(size)
            )
        };
        // 部件头补到 total 字节，含结尾的空行
        let header = |disposition: &str, total: usize| {
            let used = format!("Content-Disposition: {disposition}\r\nX-Pad: \r\n\r\n").len();
            let pad = "p".repeat(total - used);
            format!("--x\r\nContent-Disposition: {disposition}\r\nX-Pad: {pad}\r\n\r\nabc\r\n")
        };
        let app = Router::new()
            .route(
                "/",
                post(async |request: Request| format!("{:?}", read(request).await)),
            )
            .layer(DefaultBodyLimit::disable());
        for (name, body, expected) in [
            ("部件头 512", header(FILE, 512), Ok::<usize, i32>(1)),
            ("部件头 513", header(FILE, 513), Err(400)),
            ("无 name 部件头 513", header("form-data", 513), Err(400)),
            ("部件 50", part(TEXT, 1).repeat(50), Ok(50)),
            ("部件 51", part(TEXT, 1).repeat(51), Err(400)),
            (
                "没有 name、不是 form-data 的部件不计数",
                part("form-data", 1).repeat(5)
                    + &part("attachment; name=\"t\"", 1).repeat(5)
                    + &part(TEXT, 1).repeat(50),
                Ok(50),
            ),
            (
                "先报上限、后报参数没有等号",
                part("form-data; name=\"t\"; filename", 1) + &part(TEXT, 1).repeat(50),
                Err(400),
            ),
            ("文件 16 MiB", part(FILE, 16 * MB), Ok(1)),
            ("文件 16 MiB + 1", part(FILE, 16 * MB + 1), Err(400)),
            (
                "无 name 部件 16 MiB + 1",
                part("form-data", 16 * MB + 1),
                Ok(0),
            ),
            ("文本合计 2 MiB", part(TEXT, MB - 3).repeat(2), Ok(2)),
            (
                "文本合计 2 MiB + 1",
                part(TEXT, MB - 3) + &part(TEXT, MB - 2),
                Err(400),
            ),
        ] {
            let request = request("multipart/form-data; boundary=x", body + "--x--\r\n");
            let response = app.clone().oneshot(request).await.unwrap();
            let text = axum::body::to_bytes(response.into_body(), 64)
                .await
                .unwrap();
            assert_eq!(text, format!("{expected:?}"), "{name}");
        }
    }

    /// 部件声明的字符集不影响解码，字节顺序标记保留。
    #[tokio::test]
    async fn text_is_utf8() {
        for (extra, value) in [
            ("Content-Type: text/plain; charset=GBK\r\n", "目录"),
            ("", "\u{feff}ab"),
        ] {
            let body = format!(
                "--x\r\nContent-Disposition: form-data; name=\"a\"\r\n{extra}\r\n{value}\r\n--x--\r\n"
            );
            let request = request("multipart/form-data; boundary=x", body);
            let mut parts = MultipartReader::open(request).await.unwrap().unwrap();
            let part = parts.next_part().await.unwrap().unwrap();
            assert_eq!((part.text().as_str(), part.is_file), (value, false));
        }
    }

    /// 超过请求体上限仍是「上传文件过大」，不算格式错误，也不算没有部件。
    #[tokio::test]
    async fn body_limit_is_a_bad_request() {
        let app = Router::new()
            .route(
                "/",
                post(async |request: Request| format!("{:?}", read(request).await)),
            )
            .layer(DefaultBodyLimit::max(64));
        for body in [
            "a".repeat(100),
            format!("{FILE}{}\r\n--x--\r\n", "a".repeat(100)),
        ] {
            let request = request("multipart/form-data; boundary=x", body);
            let response = app.clone().oneshot(request).await.unwrap();
            let text = axum::body::to_bytes(response.into_body(), 64)
                .await
                .unwrap();
            assert_eq!(text, "Err(400)");
        }
    }

    /// 边界逐字节到达时照样识别。
    #[tokio::test]
    async fn boundary_across_chunks() {
        let chunks = |body: &str| {
            let bytes: Vec<_> = body
                .bytes()
                .map(|byte| Ok::<_, std::io::Error>(Bytes::from(vec![byte])))
                .collect();
            Body::from_stream(stream::iter(bytes))
        };
        let content_type = "multipart/form-data; boundary=boundary";
        let part = "--boundary\r\nContent-Disposition: form-data; name=\"a\"\r\n\r\n1\r\n";
        let complete = format!("{part}--boundary--\r\n");
        assert_eq!(read(request(content_type, chunks(&complete))).await, Ok(1));
        assert_eq!(
            read(request(content_type, chunks(&part[..30]))).await,
            Err(500)
        );
        assert_eq!(
            read(request(content_type, chunks("--boundar"))).await,
            Ok(0)
        );
    }
}
