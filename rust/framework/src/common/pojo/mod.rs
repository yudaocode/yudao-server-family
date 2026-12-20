//! 分页参数、分页结果与统一结果，对应 Java `PageParam`、`PageResult`、`CommonResult`。
//!
//! 只放数据类型；分页查询（`web::paginate`）、查询参数绑定与 axum 的响应转换在 [`crate::web`]。

mod page;
mod result;

pub use page::{PageParam, PageResult};
pub use result::CommonResult;
