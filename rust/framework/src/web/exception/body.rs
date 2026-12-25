//! 读取请求体、上传文件失败时的错误。

use axum::http::StatusCode;

use crate::common::exception::Error;

/// 读取 JSON、表单请求体失败。超过 [`crate::web::MAX_REQUEST_BODY_BYTES`] 报 400「请求体过大，请调整后重试」
/// （仿 Java 上传超限的文案），其它读取失败（连接中断等）报 400 请求参数不正确。
pub(crate) fn body_read_error(status: StatusCode, error: impl std::fmt::Display) -> Error {
    if status == StatusCode::PAYLOAD_TOO_LARGE {
        Error::bad_request("请求体过大，请调整后重试".to_owned())
    } else {
        Error::invalid_param(&error.to_string())
    }
}

/// 读取上传的 multipart 失败。超过上限时与 Java `maxUploadSizeExceededExceptionHandler` 一致，
/// 报 400「上传文件过大，请调整后重试」；格式错误对应 `MultipartException`，按系统异常返回。
pub(crate) fn multipart_error(
    status: StatusCode,
    error: impl Into<Box<dyn std::error::Error + Send + Sync>>,
) -> Error {
    if status == StatusCode::PAYLOAD_TOO_LARGE {
        Error::bad_request("上传文件过大，请调整后重试".to_owned())
    } else {
        Error::internal(error)
    }
}
