//! Web 层的统一入口：响应包装、错误转换、请求参数提取与校验。
//!
//! Axum 的类型只出现在本模块和各业务 crate 的 `handler.rs`。

mod binding;
mod client;
mod datetime;
mod exception;
mod json;
mod page;
mod response;
mod text;

pub(crate) use binding::form_parameter;
pub use binding::{
    MAX_REQUEST_BODY_BYTES, MultipartReader, RequestParams, ServletParams, ValidatedJson,
    ValidatedQuery, disposition_parts, parse_json_body, validate,
};
pub use client::{ClientInfo, RequestMeta};
pub use datetime::parse_date_time;
pub(crate) use exception::body_read_error;
pub use exception::multipart_error;
pub use json::jackson;
pub use page::paginate;
pub use text::TextBody;
