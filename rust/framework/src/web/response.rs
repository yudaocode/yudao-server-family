use axum::Json;
use axum::response::{IntoResponse, Response};
use serde::Serialize;

use crate::apilog::{InternalErrorInfo, ResultMeta};
use crate::error::{Error, global};

/// 统一 JSON 响应，对应 Java `CommonResult`：字段为 `code`、`msg`、`data`，空值照常输出 `null`。
///
/// 成功与错误都返回 HTTP 200，错误写在 `code` 与 `msg` 里。
#[derive(Debug, Serialize)]
pub struct CommonResult<T> {
    pub code: i32,
    pub msg: String,
    pub data: Option<T>,
}

impl<T> CommonResult<T> {
    /// 对应 Java `CommonResult.success(data)`：`code` 为 0，`msg` 为空字符串。
    pub fn success(data: Option<T>) -> Self {
        Self {
            code: global::SUCCESS.code,
            msg: String::new(),
            data,
        }
    }
}

impl CommonResult<()> {
    fn error(code: i32, msg: String) -> Self {
        Self {
            code,
            msg,
            data: None,
        }
    }
}

impl<T: Serialize> IntoResponse for CommonResult<T> {
    fn into_response(self) -> Response {
        let meta = ResultMeta {
            code: self.code,
            msg: self.msg.clone(),
        };
        let mut response = Json(self).into_response();
        response.extensions_mut().insert(meta);
        response
    }
}

/// 系统异常的错误链，供 API 错误日志使用（Rust 没有 Java 的异常堆栈）。
fn internal_info(source: &(dyn std::error::Error + 'static)) -> InternalErrorInfo {
    let mut messages = vec![source.to_string()];
    let mut current = source.source();
    while let Some(cause) = current {
        messages.push(cause.to_string());
        current = cause.source();
    }
    InternalErrorInfo {
        name: format!("{source:?}")
            .split(['(', ' ', '{'])
            .next()
            .unwrap_or_default()
            .to_owned(),
        message: messages[0].clone(),
        root_cause: messages.last().cloned().unwrap_or_default(),
        chain: messages.join("\nCaused by: "),
    }
}

/// 对应 Java `GlobalExceptionHandler` 的 `serviceExceptionHandler` 与 `defaultExceptionHandler`。
impl IntoResponse for Error {
    fn into_response(self) -> Response {
        let mut internal = None;
        let result = match self {
            // Java Issue #1196：ServiceException 的错误码是成功码时按系统异常处理
            Error::Service { code, .. } if code == global::SUCCESS.code => {
                tracing::error!("业务异常使用了成功码 0，按系统异常返回");
                internal_server_error()
            }
            Error::Service { code, msg } => {
                tracing::warn!(code, %msg, "业务异常");
                CommonResult::error(code, msg.into_owned())
            }
            Error::Internal(source) => {
                tracing::error!(error = %source, "系统异常");
                internal = Some(internal_info(source.as_ref()));
                internal_server_error()
            }
        };
        let mut response = result.into_response();
        if let Some(info) = internal {
            response.extensions_mut().insert(info);
        }
        response
    }
}

fn internal_server_error() -> CommonResult<()> {
    CommonResult::error(
        global::INTERNAL_SERVER_ERROR.code,
        global::INTERNAL_SERVER_ERROR.msg.to_owned(),
    )
}

#[cfg(test)]
mod tests {
    use axum::http::StatusCode;
    use axum::response::IntoResponse;
    use http_body_util::BodyExt;
    use serde_json::{Value, json};

    use super::CommonResult;
    use crate::error::{Error, ErrorCode};
    use crate::util::json::JsonLong;

    async fn body_of(response: axum::response::Response) -> (StatusCode, Value) {
        let status = response.status();
        let bytes = response.into_body().collect().await.unwrap().to_bytes();
        (status, serde_json::from_slice(&bytes).unwrap())
    }

    #[tokio::test]
    async fn success_with_data() {
        let response = CommonResult::success(Some(JsonLong(1))).into_response();
        let (status, body) = body_of(response).await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(body, json!({"code": 0, "msg": "", "data": 1}));
    }

    #[tokio::test]
    async fn success_without_data_outputs_null() {
        let response = CommonResult::<JsonLong>::success(None).into_response();
        let (_, body) = body_of(response).await;
        assert_eq!(body, json!({"code": 0, "msg": "", "data": null}));
    }

    #[tokio::test]
    async fn missing_param_is_http_200_code_400() {
        let (status, body) = body_of(Error::missing_param("name").into_response()).await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(
            body,
            json!({"code": 400, "msg": "请求参数缺失:name", "data": null})
        );
    }

    #[tokio::test]
    async fn service_error_keeps_code_and_msg() {
        let error = Error::service(ErrorCode::new(1_002_015_000, "租户不存在"));
        let (status, body) = body_of(error.into_response()).await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(
            body,
            json!({"code": 1_002_015_000, "msg": "租户不存在", "data": null})
        );
    }

    #[tokio::test]
    async fn service_error_with_success_code_becomes_system_error() {
        let error = Error::service(ErrorCode::new(0, "成功"));
        let (_, body) = body_of(error.into_response()).await;
        assert_eq!(body, json!({"code": 500, "msg": "系统异常", "data": null}));
    }

    #[tokio::test]
    async fn internal_error_hides_cause() {
        let error = Error::internal("connection refused");
        let (status, body) = body_of(error.into_response()).await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(body, json!({"code": 500, "msg": "系统异常", "data": null}));
    }
}
