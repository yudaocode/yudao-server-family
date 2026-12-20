//! 业务错误与错误码，对应 Java 的 `ErrorCode`、`ServiceException` 与 `GlobalErrorCodeConstants`。
//!
//! 这里不依赖 Axum；转成 HTTP 响应的逻辑在 [`crate::web`]。

mod error;
mod error_code;

pub use error::{Error, ErrorSite, Located, Result};
pub use error_code::{ErrorCode, global};
