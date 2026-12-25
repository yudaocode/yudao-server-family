//! 按流读取上传的 multipart 请求，缺少部件与格式错误的区分同 Spring `StandardServletMultipartResolver`。

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use axum::body::Body;
use axum::extract::multipart::Field;
use axum::extract::{FromRequest, Multipart, Request};
use axum::http::header::{CONTENT_DISPOSITION, CONTENT_TYPE};
use futures_util::StreamExt;

use super::form::disposition_parts;
use crate::common::exception::{Error, Result};
use crate::web::multipart_error;

/// `multipart/form-data` 请求的部件。格式错误（部件截断、缺少 boundary、`Content-Disposition` 的参数没有等号）按系统
/// 异常返回，对应 Java `MultipartException`；正文里没有出现边界时视为没有部件，由调用方按缺少文件处理。
pub struct MultipartReader {
    parts: Multipart,
    /// 正文里出现过边界。解析库对「没有边界」与「部件头被截断」报同一个错误，由这里区分。
    boundary_seen: Arc<AtomicBool>,
}

impl MultipartReader {
    /// 不是 `multipart/form-data` 时返回 `None`。
    pub async fn open(request: Request) -> Result<Option<Self>> {
        let content_type = request
            .headers()
            .get(CONTENT_TYPE)
            .map(|value| String::from_utf8_lossy(value.as_bytes()).into_owned())
            .unwrap_or_default();
        let params = disposition_parts(&content_type);
        if !params[0].eq_ignore_ascii_case("multipart/form-data") {
            return Ok(None);
        }
        let boundary = params
            .iter()
            .skip(1)
            .filter_map(|param| param.split_once('='))
            .find(|(name, _)| name.trim().eq_ignore_ascii_case("boundary"))
            .map(|(_, value)| format!("--{}", value.trim().trim_matches('"')))
            .ok_or_else(|| Error::internal("multipart 请求缺少 boundary"))?;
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
        }))
    }

    pub async fn next_field(&mut self) -> Result<Option<Field<'_>>> {
        let field = match self.parts.next_field().await {
            Ok(field) => field,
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
        let invalid = field.as_ref().is_some_and(|field| {
            field.name().is_some()
                && field
                    .headers()
                    .get(CONTENT_DISPOSITION)
                    .is_some_and(|value| {
                        disposition_parts(&String::from_utf8_lossy(value.as_bytes()))
                            .iter()
                            .skip(1)
                            .any(|part| !part.is_empty() && !part.contains('='))
                    })
        });
        if invalid {
            return Err(Error::internal("Content-Disposition 的参数没有等号"));
        }
        Ok(field)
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
        while let Some(field) = parts.next_field().await.map_err(|e| e.code())? {
            field
                .bytes()
                .await
                .map_err(|e| multipart_error(e.status(), e).code())?;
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
            ("application/json", Ok(0)),
        ] {
            assert_eq!(
                read(request(content_type, body.clone())).await,
                expected,
                "{content_type}"
            );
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
