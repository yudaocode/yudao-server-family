//! Web 层的统一入口：响应包装、错误转换、请求参数提取与校验。
//!
//! Axum 的类型只出现在本模块和各业务 crate 的 `handler.rs`。

mod client;
pub mod jackson;
mod json_bind;
mod page;
mod params;
mod response;
mod text;
mod validated;

pub use client::{ClientInfo, RequestMeta};
pub use page::{PageParam, PageResult, paginate, parse_date_time};
pub use params::{RequestParams, ServletParams};
pub use response::CommonResult;
pub use text::TextBody;
pub use validated::{ValidatedJson, ValidatedQuery, parse_json_body, validate};

use axum::http::StatusCode;

use crate::error::Error;

/// 请求体上限 32 MB，对应 Java `spring.servlet.multipart.max-request-size`。Java 对 JSON、表单
/// 请求体不设上限，Rust 统一用这一显式值：server 以 `DefaultBodyLimit` 设到全局，上传接口同值。
pub const MAX_REQUEST_BODY_BYTES: usize = 32 * 1024 * 1024;

/// 读取 JSON、表单请求体失败。超过 [`MAX_REQUEST_BODY_BYTES`] 报 400「请求体过大，请调整后重试」
/// （仿 Java 上传超限的文案），其它读取失败（连接中断等）报 400 请求参数不正确。
pub(crate) fn body_read_error(status: StatusCode, error: impl std::fmt::Display) -> Error {
    if status == StatusCode::PAYLOAD_TOO_LARGE {
        Error::bad_request("请求体过大，请调整后重试".to_owned())
    } else {
        Error::invalid_param(&error.to_string())
    }
}

/// 读取上传的 multipart 失败。超过上限时与 Java `maxUploadSizeExceededExceptionHandler` 一致，
/// 报 400「上传文件过大，请调整后重试」。
pub fn multipart_error(status: StatusCode, error: impl std::fmt::Display) -> Error {
    if status == StatusCode::PAYLOAD_TOO_LARGE {
        Error::bad_request("上传文件过大，请调整后重试".to_owned())
    } else {
        Error::invalid_param(&error.to_string())
    }
}
