//! 请求参数绑定：查询串与表单参数（`params`），请求体与查询对象的绑定和校验（`validated`）。

mod params;
mod validated;

pub use params::{RequestParams, ServletParams};
pub use validated::{ValidatedJson, ValidatedQuery, parse_json_body, validate};
