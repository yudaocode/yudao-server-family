//! JSON 请求体绑定：Jackson 2.21.4 的词法与逐值转换（`jackson`），通用请求体绑定（`json_bind`）。

pub mod jackson;
pub(in crate::web) mod json_bind;
