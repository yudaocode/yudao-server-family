//! Servlet 请求参数中的表单字段。供认证过滤器读取，正文保留给后续处理器。

use axum::body::{Body, Bytes};
use axum::extract::{FromRequest, Request};
use axum::http::StatusCode;
use axum::http::header::{CONTENT_LENGTH, CONTENT_TYPE};

use super::multipart::parse_parts;
use crate::common::exception::{Error, Result};

/// Tomcat Connector 默认 maxPostSize 2 MiB。
pub(super) const MAX_FORM_SIZE: usize = 2 * 1024 * 1024;

/// 按 `;` 切分，双引号内的 `;` 不切（`\"` 不结束引号），各段去首尾空白。
pub fn disposition_parts(header: &str) -> Vec<String> {
    let mut parts = Vec::new();
    let mut current = String::new();
    let mut quoted = false;
    let mut escaped = false;
    for c in header.chars() {
        match c {
            '"' if !escaped => {
                quoted = !quoted;
                current.push(c);
            }
            ';' if !quoted => {
                parts.push(current.trim().to_owned());
                current.clear();
            }
            _ => current.push(c),
        }
        escaped = c == '\\' && !escaped;
    }
    parts.push(current.trim().to_owned());
    parts
}

/// 查询串未提供参数时才尝试请求正文。文件内容不参与参数绑定。
pub(crate) async fn form_parameter(request: &mut Request, key: &str) -> Result<Option<String>> {
    let Some(content_type) = request
        .headers()
        .get(CONTENT_TYPE)
        .and_then(|h| h.to_str().ok())
    else {
        return Ok(None);
    };
    let mime = content_type.split(';').next().unwrap_or_default().trim();
    let multipart = mime.eq_ignore_ascii_case("multipart/form-data");
    if !multipart && !mime.eq_ignore_ascii_case("application/x-www-form-urlencoded") {
        return Ok(None);
    }
    if !multipart
        && request
            .headers()
            .get(CONTENT_LENGTH)
            .and_then(|v| v.to_str().ok())
            .and_then(|n| n.parse::<usize>().ok())
            .is_some_and(|n| n > MAX_FORM_SIZE)
    {
        return Ok(None);
    }
    // 沿用 server 的 DefaultBodyLimit，读取后的 Bytes 同时交给参数解析和下游处理器。
    let mut copy = Request::new(std::mem::take(request.body_mut()));
    *copy.extensions_mut() = request.extensions().clone();
    let bytes = Bytes::from_request(copy, &()).await.map_err(|e| {
        if e.status() == StatusCode::PAYLOAD_TOO_LARGE {
            upload_too_large()
        } else {
            Error::invalid_param(&e.to_string())
        }
    })?;
    *request.body_mut() = Body::from(bytes.clone());
    if multipart {
        let content_type = request.headers()[CONTENT_TYPE].as_bytes();
        Ok(parse_parts(content_type, &bytes)?
            .iter()
            .find(|part| !part.is_file && part.name == key)
            .map(|part| part.text()))
    } else if bytes.len() > MAX_FORM_SIZE {
        Ok(None)
    } else {
        Ok(form_urlencoded::parse(&bytes)
            .find(|(name, _)| name == key)
            .map(|(_, value)| value.into_owned()))
    }
}

pub(super) fn upload_too_large() -> Error {
    Error::bad_request("上传文件过大，请调整后重试".to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn form_token_is_a_text_parameter() {
        let mut form = Request::post("/")
            .header(CONTENT_TYPE, "application/x-www-form-urlencoded")
            .body(Body::from("token=one%2Btwo&token=three"))
            .unwrap();
        assert_eq!(
            form_parameter(&mut form, "token").await.unwrap().as_deref(),
            Some("one+two")
        );
        let part = |attr: &str, value: &str| {
            format!(
                "--x\r\nContent-Disposition: form-data; name=\"token\"{attr}\r\n\r\n{value}\r\n"
            )
        };
        let body = part("; filename=\"\"", "file") + &part("", "text") + "--x--\r\n";
        let mut request = Request::post("/")
            .header(CONTENT_TYPE, "Multipart/Form-Data; boundary=x")
            .body(Body::from(body.clone()))
            .unwrap();
        assert_eq!(
            form_parameter(&mut request, "token")
                .await
                .unwrap()
                .as_deref(),
            Some("text")
        );
        assert_eq!(
            axum::body::to_bytes(request.into_body(), 1024)
                .await
                .unwrap(),
            body
        );
    }

    #[tokio::test]
    async fn invalid_later_part_rejects_the_entire_form() {
        let part = "--x\r\nContent-Disposition: form-data; name=\"token\"\r\n\r\nvalue\r\n";
        let broken =
            "--x\r\nContent-Disposition: form-data; name=\"file\"; filename\r\n\r\ncontent\r\n";
        let form = |body: String| {
            Request::post("/")
                .header(CONTENT_TYPE, "multipart/form-data; boundary=x")
                .body(Body::from(body + "--x--\r\n"))
                .unwrap()
        };
        assert!(matches!(
            form_parameter(&mut form(part.repeat(51)), "token").await,
            Err(Error::Service { code: 400, .. })
        ));
        assert!(matches!(
            form_parameter(&mut form(part.to_owned() + broken), "token").await,
            Err(Error::Internal(_))
        ));
    }
}
