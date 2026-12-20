//! 请求体大小上限。

/// 请求体上限 32 MB，对应 Java `spring.servlet.multipart.max-request-size`。Java 对 JSON、表单
/// 请求体不设上限，Rust 统一用这一显式值：server 以 `DefaultBodyLimit` 设到全局，上传接口同值。
pub const MAX_REQUEST_BODY_BYTES: usize = 32 * 1024 * 1024;
