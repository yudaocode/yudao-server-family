//! Web 层的统一入口：响应包装、错误转换、请求参数提取与校验。
//!
//! Axum 的类型只出现在本模块和各业务 crate 的 `handler.rs`。

mod binding;
mod client;
mod datetime;
mod exception;
mod firewall;
mod json;
mod page;
mod response;
mod text;

pub(crate) use binding::form_parameter;
pub use binding::{
    FILE_TYPE, MAX_REQUEST_BODY_BYTES, MultipartForm, RequestParams, ServletParams, ValidatedJson,
    ValidatedQuery, parse_json_body, validate,
};
pub use client::{ClientInfo, RequestMeta};
pub use datetime::parse_date_time;
pub(crate) use exception::{body_read_error, multipart_error};
pub use firewall::request_firewall;
pub use json::jackson;
pub use page::paginate;
pub use text::TextBody;
