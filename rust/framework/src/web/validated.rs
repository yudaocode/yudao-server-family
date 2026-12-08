//! 请求体与查询参数的绑定和校验，对应 Java `@Valid @RequestBody` 与 `@Valid` 查询对象。
//!
//! 失败时按 Java `GlobalExceptionHandler` 输出：HTTP 200，`code` 400，
//! 校验失败为 `请求参数不正确:{首个字段错误}`，类型或格式错误为 `请求参数类型错误...`。

use axum::body::Bytes;
use axum::extract::{FromRequest, FromRequestParts, Request};
use axum::http::header::CONTENT_TYPE;
use axum::http::request::Parts;
use serde::de::DeserializeOwned;
use validator::{Validate, ValidationErrors, ValidationErrorsKind};

use super::jackson::{self, Failure};
use super::params::RequestParams;
use crate::error::{Error, Result, global};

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
            // Spring 对缺失的 Content-Type 按 application/octet-stream 处理
            let shown = content_type.unwrap_or_else(|| "application/octet-stream".to_owned());
            return Err(Error::bad_request(format!(
                "请求类型不正确:Content-Type '{shown}' is not supported"
            )));
        }
        let body = Bytes::from_request(request, state)
            .await
            .map_err(|error| super::body_read_error(error.status(), &error))?;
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

/// 解析 JSON 请求体，错误映射见 Java `methodArgumentTypeInvalidFormatExceptionHandler`。
pub fn parse_json_body<T: DeserializeOwned>(body: &[u8]) -> Result<T> {
    if body.iter().all(u8::is_ascii_whitespace) {
        return Err(Error::bad_request(
            "请求参数类型错误: request body 缺失".to_owned(),
        ));
    }
    // JSON 语法错误在 Java 落入兜底的系统异常
    let mut value: serde_json::Value = serde_json::from_slice(body).map_err(Error::internal)?;
    // 先按原文直接反序列化：`web::jackson` 字段看得到数字的原始写法
    match from_text::<T>(body) {
        Ok(parsed) => return Ok(parsed),
        Err((path, message)) => {
            if let Some(failure) = jackson::classify(&message) {
                return Err(jackson_error(failure, &path));
            }
        }
    }
    // 每轮至多修正一个值；上限防止类型来回转换
    for _ in 0..64 {
        let error = match serde_path_to_error::deserialize::<_, T>(&value) {
            Ok(parsed) => {
                // 修正后的文档按原始数字写回再解析一次，`web::jackson` 字段按原文定论
                let literals = std::str::from_utf8(body)
                    .map(jackson::number_literals)
                    .unwrap_or_default();
                let text = jackson::render(&value, &literals);
                return match from_text::<T>(text.as_bytes()) {
                    Ok(parsed) => Ok(parsed),
                    Err((path, message)) => match jackson::classify(&message) {
                        Some(failure) => Err(jackson_error(failure, &path)),
                        None => Ok(parsed),
                    },
                };
            }
            Err(error) => error,
        };
        let path = error.path().to_string();
        let message = error.inner().to_string();
        // 选用 `web::jackson` 逐值绑定的字段已按 Jackson 判定，不再回退
        if let Some(failure) = jackson::classify(&message) {
            return Err(jackson_error(failure, &path));
        }
        // 按 Jackson 默认的标量转换修正出错的那个值后重试；修不了就按类型错误返回
        let coerced =
            node_at(&mut value, error.path()).and_then(|node| coerce_scalar(node, &message));
        if coerced.is_none() {
            if path.is_empty() || path == "." {
                return Err(Error::bad_request("请求参数类型错误".to_owned()));
            }
            return Err(Error::bad_request(format!("请求参数类型错误:{path}")));
        }
    }
    Err(Error::bad_request("请求参数类型错误".to_owned()))
}

/// 直接按 JSON 原文反序列化；失败时返回字段路径与错误文本（去掉 `serde_json` 追加的位置，与按 `Value`
/// 反序列化时的文本一致）。
fn from_text<T: DeserializeOwned>(text: &[u8]) -> std::result::Result<T, (String, String)> {
    let mut deserializer = serde_json::Deserializer::from_slice(text);
    serde_path_to_error::deserialize(&mut deserializer).map_err(|error| {
        let inner = error.inner();
        let mut message = inner.to_string();
        if inner.line() > 0 {
            let position = format!(" at line {} column {}", inner.line(), inner.column());
            if message.ends_with(&position) {
                message.truncate(message.len() - position.len());
            }
        }
        (error.path().to_string(), message)
    })
}

fn jackson_error(failure: Failure<'_>, path: &str) -> Error {
    match failure {
        Failure::InvalidFormat(value) => Error::bad_request(format!("请求参数类型错误:{value}")),
        Failure::MismatchedInput(suffix) => {
            Error::bad_request(format!("请求参数类型错误:{path}{suffix}"))
        }
        Failure::InputCoercion => Error::internal(format!("JSON 数值超出 Java 类型范围：{path}")),
    }
}

fn node_at<'a>(
    value: &'a mut serde_json::Value,
    path: &serde_path_to_error::Path,
) -> Option<&'a mut serde_json::Value> {
    use serde_path_to_error::Segment;
    let mut node = value;
    for segment in path.iter() {
        node = match segment {
            Segment::Seq { index } => node.get_mut(*index)?,
            Segment::Map { key } => node.get_mut(key.as_str())?,
            Segment::Enum { .. } | Segment::Unknown => return None,
        };
    }
    Some(node)
}

/// Jackson 默认允许的标量转换：`""` → null，数字/布尔字符串 → 数字/布尔，数字/布尔 → 字符串。
/// 成功修改时返回 `Some(())`。
fn coerce_scalar(node: &mut serde_json::Value, message: &str) -> Option<()> {
    use serde_json::Value;
    let replacement = match node {
        Value::String(text) if text.is_empty() => Value::Null,
        Value::String(text) if message.contains("expected a boolean") => match text.as_str() {
            "true" => Value::Bool(true),
            "false" => Value::Bool(false),
            _ => return None,
        },
        Value::String(text) => {
            if let Ok(number) = text.trim().parse::<i64>() {
                Value::from(number)
            } else {
                serde_json::Number::from_f64(text.trim().parse::<f64>().ok()?).map(Value::Number)?
            }
        }
        Value::Number(number) if message.contains("expected a string") => {
            Value::String(number.to_string())
        }
        Value::Bool(flag) if message.contains("expected a string") => {
            Value::String(flag.to_string())
        }
        _ => return None,
    };
    *node = replacement;
    Some(())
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
    use crate::error::Error;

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

    #[test]
    fn json_errors() {
        assert_eq!(
            message(parse_json_body::<Login>(b"").unwrap_err()),
            "请求参数类型错误: request body 缺失"
        );
        assert_eq!(
            message(parse_json_body::<Login>(br#"{"username":"abcd","status":"x"}"#).unwrap_err()),
            "请求参数类型错误:status"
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
            "请求参数类型错误:sort"
        );
    }
}
