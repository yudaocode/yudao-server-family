//! Web 层的统一入口：响应包装、错误转换、请求参数提取。
//!
//! Axum 的类型只出现在本模块和各业务 crate 的 `handler.rs`。

mod params;
mod response;

pub use params::RequestParams;
pub use response::CommonResult;
