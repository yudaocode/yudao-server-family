//! 业务错误与系统异常的 HTTP 映射，对应 Java `GlobalExceptionHandler` 的 `serviceExceptionHandler` 与
//! `defaultExceptionHandler`：都返回 HTTP 200，错误写在统一结果的 `code` 与 `msg` 里。

use axum::response::{IntoResponse, Response};

use crate::apilog::InternalErrorInfo;
use crate::common::exception::{Error, Located, global};
use crate::common::pojo::CommonResult;

/// 系统异常的错误链与产生位置，供 API 错误日志使用（Rust 没有 Java 的异常堆栈，栈只记产生位置一帧）。
fn internal_info(source: &(dyn std::error::Error + 'static)) -> InternalErrorInfo {
    let mut messages = vec![source.to_string()];
    let mut current = source.source();
    while let Some(cause) = current {
        messages.push(cause.to_string());
        current = cause.source();
    }
    let site = source.downcast_ref::<Located>().map(Located::site);
    let mut chain = messages[0].clone();
    if let Some(site) = &site {
        chain.push_str(&format!(
            "\n\tat {}.{}({}:{})",
            site.class_name, site.method_name, site.file_name, site.line_number
        ));
    }
    for cause in &messages[1..] {
        chain.push_str("\nCaused by: ");
        chain.push_str(cause);
    }
    // 字符串错误的 Debug 是原文，不能把首词（可能含请求数据）当作异常类名。
    let name = "InternalError".to_owned();
    let message = format!("{name}: {}", messages[0]);
    let root_cause = format!("{name}: {}", messages.last().expect("错误链包含自身"));
    InternalErrorInfo {
        name,
        message,
        root_cause,
        chain,
        site,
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

    use crate::common::exception::{Error, ErrorCode};

    async fn body_of(response: axum::response::Response) -> (StatusCode, Value) {
        let status = response.status();
        let bytes = response.into_body().collect().await.unwrap().to_bytes();
        (status, serde_json::from_slice(&bytes).unwrap())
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

    /// 错误日志的类名、文件名、方法名与行号取 `Error::internal` 的调用处。
    #[test]
    fn internal_error_records_site() {
        let line = line!() + 1;
        let error = Error::internal("boom");
        let Error::Internal(source) = error else {
            panic!("应为系统异常");
        };
        let info = super::internal_info(source.as_ref());
        let site = info.site.expect("应记录产生位置");
        assert_eq!(site.file_name, "handler.rs");
        assert_eq!(site.line_number, line as i32);
        assert_eq!(site.method_name, "internal_error_records_site");
        assert_eq!(
            site.class_name,
            "yudao_framework::web::exception::handler::tests"
        );
        assert_eq!(info.message, "InternalError: boom");
        assert!(info.chain.starts_with("boom\n\tat yudao_framework::web::exception::handler::tests.internal_error_records_site(handler.rs:"));
    }

    #[tokio::test]
    async fn internal_error_hides_cause() {
        let error = Error::internal("connection refused");
        let (status, body) = body_of(error.into_response()).await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(body, json!({"code": 500, "msg": "系统异常", "data": null}));
    }
}
