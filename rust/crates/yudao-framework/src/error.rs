//! 业务错误与错误码，对应 Java 的 `ErrorCode`、`ServiceException` 与 `GlobalErrorCodeConstants`。
//!
//! 这里不依赖 Axum；转成 HTTP 响应的逻辑在 [`crate::web`]。

use std::borrow::Cow;

/// 错误码：数值与文案与 Java 的 `ErrorCode` 一致。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ErrorCode {
    pub code: i32,
    pub msg: &'static str,
}

impl ErrorCode {
    pub const fn new(code: i32, msg: &'static str) -> Self {
        Self { code, msg }
    }
}

/// 全局错误码，取值见 Java `GlobalErrorCodeConstants`。只列出已用到的项。
pub mod global {
    use super::ErrorCode;

    pub const SUCCESS: ErrorCode = ErrorCode::new(0, "成功");
    pub const BAD_REQUEST: ErrorCode = ErrorCode::new(400, "请求参数不正确");
    pub const INTERNAL_SERVER_ERROR: ErrorCode = ErrorCode::new(500, "系统异常");
}

pub type Result<T, E = Error> = std::result::Result<T, E>;

#[derive(Debug, thiserror::Error)]
pub enum Error {
    /// 业务异常，对应 Java `ServiceException`：原样返回 `code` 与 `msg`。
    #[error("[{code}] {msg}")]
    Service { code: i32, msg: Cow<'static, str> },
    /// 系统异常，对应 Java `GlobalExceptionHandler#defaultExceptionHandler`：
    /// 对外只返回 500「系统异常」，原因写日志。
    #[error(transparent)]
    Internal(Box<dyn std::error::Error + Send + Sync>),
}

impl Error {
    pub fn service(error_code: ErrorCode) -> Self {
        Self::Service {
            code: error_code.code,
            msg: Cow::Borrowed(error_code.msg),
        }
    }

    /// 对应 Java `MissingServletRequestParameterException`：`请求参数缺失:{name}`。
    pub fn missing_param(name: &str) -> Self {
        Self::Service {
            code: global::BAD_REQUEST.code,
            msg: Cow::Owned(format!("请求参数缺失:{name}")),
        }
    }

    pub fn internal(source: impl Into<Box<dyn std::error::Error + Send + Sync>>) -> Self {
        Self::Internal(source.into())
    }
}

impl From<sea_orm::DbErr> for Error {
    fn from(err: sea_orm::DbErr) -> Self {
        Self::internal(err)
    }
}
