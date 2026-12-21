//! 请求体与查询参数的绑定和校验，对应 Java `@Valid @RequestBody` 与 `@Valid` 查询对象。
//!
//! 失败时按 Java `GlobalExceptionHandler` 输出：HTTP 200，`code` 400，
//! 校验失败为 `请求参数不正确:{首个字段错误}`，类型或格式错误为 `请求参数类型错误...`。

use axum::body::{Bytes, HttpBody};
use axum::extract::{FromRequest, FromRequestParts, Request};
use axum::http::header::CONTENT_TYPE;
use axum::http::request::Parts;
use serde::de::DeserializeOwned;
use validator::{Validate, ValidationErrors, ValidationErrorsKind};

use super::params::RequestParams;
use crate::common::exception::{Error, Result, global};
use crate::web::json::json_bind;

/// 校验对象，失败时取首个错误的 message。
///
/// 多个字段同时出错时，Java 的顺序取决于 Hibernate Validator 的遍历顺序；这里按字段名排序取第一个，保证稳定。
pub fn validate<T: Validate>(value: &T) -> Result<()> {
    value
        .validate()
        .map_err(|errors| Error::invalid_param(&first_message(&errors)))
}

fn first_message(errors: &ValidationErrors) -> String {
    let mut fields: Vec<_> = errors.errors().iter().collect();
    fields.sort_by(|left, right| left.0.cmp(right.0));
    for (field, kind) in fields {
        match kind {
            ValidationErrorsKind::Field(list) => {
                if let Some(error) = list.first() {
                    return error
                        .message
                        .as_ref()
                        .map(ToString::to_string)
                        .unwrap_or_else(|| format!("{field} {}", error.code));
                }
            }
            ValidationErrorsKind::Struct(inner) => return first_message(inner),
            ValidationErrorsKind::List(items) => {
                if let Some(inner) = items.values().next() {
                    return first_message(inner);
                }
            }
        }
    }
    global::BAD_REQUEST.msg.to_owned()
}

/// `@Valid @RequestBody`：要求 `Content-Type` 为 JSON，反序列化后校验。
pub struct ValidatedJson<T>(pub T);

impl<T, S> FromRequest<S> for ValidatedJson<T>
where
    T: DeserializeOwned + Validate,
    S: Send + Sync,
{
    type Rejection = Error;

    async fn from_request(request: Request, state: &S) -> Result<Self, Self::Rejection> {
        let content_type = request
            .headers()
            .get(CONTENT_TYPE)
            .and_then(|value| value.to_str().ok())
            .map(ToOwned::to_owned);
        if !content_type.as_deref().is_some_and(is_json) {
            // Spring 在没有媒体类型且没有正文时判定缺少必填请求体。
            if content_type.is_none() && request.body().is_end_stream() {
                return Err(Error::bad_request(json_bind::MISSING_BODY.to_owned()));
            }
            // Spring 对缺失的 Content-Type 按 application/octet-stream 处理
            let shown = content_type.unwrap_or_else(|| "application/octet-stream".to_owned());
            return Err(Error::bad_request(format!(
                "请求类型不正确:Content-Type '{shown}' is not supported"
            )));
        }
        let body = Bytes::from_request(request, state)
            .await
            .map_err(|error| crate::web::body_read_error(error.status(), &error))?;
        let value = parse_json_body(&body)?;
        validate(&value)?;
        Ok(Self(value))
    }
}

fn is_json(content_type: &str) -> bool {
    let mime = content_type
        .split(';')
        .next()
        .unwrap_or_default()
        .trim()
        .to_ascii_lowercase();
    mime == "application/json" || mime.ends_with("+json")
}

/// 解析 JSON 请求体：按 Jackson 默认配置绑定（`web::json::json_bind`），错误映射见 Java
/// `methodArgumentTypeInvalidFormatExceptionHandler`。
pub fn parse_json_body<T: DeserializeOwned>(body: &[u8]) -> Result<T> {
    if body.iter().all(u8::is_ascii_whitespace) {
        return Err(Error::bad_request(json_bind::MISSING_BODY.to_owned()));
    }
    json_bind::bind(body)
}

/// `@Valid` 查询对象：把查询参数绑定到结构体后校验。
///
/// 同名参数按 Spring 规则用 `,` 连接；`Vec` 字段请用 [`RequestParams`] 自行拆分。
pub struct ValidatedQuery<T>(pub T);

impl<T, S> FromRequestParts<S> for ValidatedQuery<T>
where
    T: DeserializeOwned + Validate,
    S: Send + Sync,
{
    type Rejection = Error;

    async fn from_request_parts(parts: &mut Parts, _state: &S) -> Result<Self, Self::Rejection> {
        let params = RequestParams::from_query(parts.uri.query().unwrap_or_default());
        let value = params.bind::<T>()?;
        validate(&value)?;
        Ok(Self(value))
    }
}

#[cfg(test)]
mod tests {
    use serde::Deserialize;
    use validator::Validate;

    use super::{parse_json_body, validate};
    use crate::common::exception::Error;

    #[derive(Debug, Deserialize, Validate)]
    #[serde(rename_all = "camelCase")]
    struct Login {
        #[validate(length(min = 4, max = 16, message = "账号长度为 4-16 位"))]
        username: String,
        #[validate(range(min = 0, message = "状态不正确"))]
        status: Option<i32>,
    }

    fn message(error: Error) -> String {
        match error {
            Error::Service { msg, .. } => msg.into_owned(),
            Error::Internal(source) => format!("internal: {source}"),
        }
    }

    #[test]
    fn validation_message() {
        let value: Login = parse_json_body(br#"{"username":"ab"}"#).unwrap();
        assert_eq!(
            message(validate(&value).unwrap_err()),
            "请求参数不正确:账号长度为 4-16 位"
        );
    }

    #[tokio::test]
    async fn missing_content_type_distinguishes_empty_and_nonempty_body() {
        use axum::body::Body;
        use axum::extract::{FromRequest, Request};
        for (body, expected) in [
            (Body::empty(), "请求参数类型错误: request body 缺失"),
            (
                Body::from("x"),
                "请求类型不正确:Content-Type 'application/octet-stream' is not supported",
            ),
        ] {
            let request = Request::post("/login").body(body).unwrap();
            let result = super::ValidatedJson::<Login>::from_request(request, &()).await;
            assert_eq!(message(result.err().unwrap()), expected);
        }
    }

    #[test]
    fn json_errors() {
        assert_eq!(
            message(parse_json_body::<Login>(b"").unwrap_err()),
            "请求参数类型错误: request body 缺失"
        );
        assert_eq!(
            message(parse_json_body::<Login>(br#"{"username":"abcd","status":"x"}"#).unwrap_err()),
            "请求参数类型错误:x"
        );
        assert!(message(parse_json_body::<Login>(b"{").unwrap_err()).starts_with("internal"));
    }

    #[test]
    fn jackson_scalar_coercion() {
        #[derive(Debug, serde::Deserialize, PartialEq)]
        #[serde(rename_all = "camelCase")]
        struct Form {
            dept_id: Option<i64>,
            sort: Option<i32>,
            enabled: Option<bool>,
            name: Option<String>,
            ids: Option<Vec<i64>>,
        }
        let form: Form = parse_json_body(
            br#"{"deptId":"","sort":"3","enabled":"true","name":12,"ids":["1",2]}"#,
        )
        .unwrap();
        assert_eq!(
            form,
            Form {
                dept_id: None,
                sort: Some(3),
                enabled: Some(true),
                name: Some("12".into()),
                ids: Some(vec![1, 2]),
            }
        );
        assert_eq!(
            message(parse_json_body::<Form>(br#"{"sort":"x"}"#).unwrap_err()),
            "请求参数类型错误:x"
        );
    }
}
