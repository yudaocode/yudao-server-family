//! 文本请求体，对应 Java `ServletUtils.getBody(request)` 与 `@RequestBody String`。
//!
//! 读取失败（超过 [`super::MAX_REQUEST_BODY_BYTES`]、连接中断）按统一响应返回，不用 Axum `String`
//! 提取器的纯文本拒绝。按 UTF-8 解码，非法字节替换为 U+FFFD（Java 按请求字符集解码，同样不报错）。

use axum::body::Bytes;
use axum::extract::{FromRequest, Request};

use crate::common::exception::{Error, Result};

/// 整个请求体的文本。
pub struct TextBody {
    raw: String,
    form: bool,
}

impl<S: Send + Sync> FromRequest<S> for TextBody {
    type Rejection = Error;

    async fn from_request(request: Request, state: &S) -> Result<Self, Self::Rejection> {
        let form = request.method() == axum::http::Method::POST
            && request
                .headers()
                .get(axum::http::header::CONTENT_TYPE)
                .and_then(|value| value.to_str().ok())
                .and_then(|value| value.split(';').next())
                .is_some_and(|mime| {
                    mime.trim()
                        .eq_ignore_ascii_case("application/x-www-form-urlencoded")
                });
        let body = Bytes::from_request(request, state)
            .await
            .map_err(|error| super::body_read_error(error.status(), &error))?;
        Ok(Self {
            raw: String::from_utf8_lossy(&body).into_owned(),
            form,
        })
    }
}

impl TextBody {
    /// Servlet 已从 POST 表单提取参数，直接读取输入流得到空串。
    pub fn servlet_body(&self) -> &str {
        if self.form { "" } else { &self.raw }
    }

    /// `@RequestBody String`（必填）：请求体为空时报 400「请求参数类型错误: request body 缺失」，
    /// 只有空白字符时照常返回（Spring `StringHttpMessageConverter` 原样读取）。
    pub fn required(self) -> Result<String> {
        // Spring ServletServerHttpRequest 对表单按已解析的参数重新编码。
        let body = if self.form {
            form_urlencoded::Serializer::new(String::new())
                .extend_pairs(form_urlencoded::parse(self.raw.as_bytes()))
                .finish()
        } else {
            self.raw
        };
        if body.is_empty() {
            return Err(Error::bad_request(
                "请求参数类型错误: request body 缺失".to_owned(),
            ));
        }
        Ok(body)
    }
}

#[cfg(test)]
mod tests {
    use axum::body::Body;

    use super::*;

    async fn extract(body: Body) -> Result<TextBody> {
        TextBody::from_request(Request::post("/").body(body).unwrap(), &()).await
    }

    #[tokio::test]
    async fn reads_text_and_replaces_invalid_utf8() {
        let text = extract(Body::from(vec![b'a', 0xFF, b'b'])).await.unwrap();
        assert_eq!(text.raw, "a\u{FFFD}b");
        assert_eq!(
            extract(Body::from(" ")).await.unwrap().required().unwrap(),
            " "
        );
        let error = extract(Body::empty())
            .await
            .unwrap()
            .required()
            .unwrap_err();
        assert_eq!(
            error.to_string(),
            "[400] 请求参数类型错误: request body 缺失"
        );
    }

    #[tokio::test]
    async fn servlet_consumes_post_form_before_message_conversion() {
        let request = Request::post("/")
            .header(
                "content-type",
                "application/x-www-form-urlencoded; charset=UTF-8",
            )
            .body(Body::from("[]"))
            .unwrap();
        let body = TextBody::from_request(request, &()).await.unwrap();
        assert_eq!(body.servlet_body(), "");
        assert_eq!(body.required().unwrap(), "%5B%5D=");
    }

    #[tokio::test]
    async fn oversized_body_is_a_unified_error() {
        use axum::extract::DefaultBodyLimit;
        use axum::routing::post;
        use tower::ServiceExt;

        let app = axum::Router::new()
            .route("/", post(|text: TextBody| async move { text.raw }))
            .layer(DefaultBodyLimit::max(4));
        let response = app
            .oneshot(Request::post("/").body(Body::from("12345")).unwrap())
            .await
            .unwrap();
        assert_eq!(response.status(), axum::http::StatusCode::OK);
        let body = axum::body::to_bytes(response.into_body(), 1024)
            .await
            .unwrap();
        let json: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(json["code"], 400);
        assert_eq!(json["msg"], "请求体过大，请调整后重试");
    }
}
