//! HTTP 异常映射：业务错误与系统异常转为统一结果（`handler`），对应 Java `GlobalExceptionHandler`；
//! 读取请求体与上传失败的错误（`body`）。

mod body;
mod handler;

pub(crate) use body::body_read_error;
pub use body::multipart_error;
