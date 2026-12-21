use serde::Serialize;

use crate::common::exception::global;

/// 统一 JSON 响应，对应 Java `CommonResult`：字段为 `code`、`msg`、`data`，空值照常输出 `null`。
///
/// 成功与错误都返回 HTTP 200，错误写在 `code` 与 `msg` 里；转成 HTTP 响应的逻辑在 [`crate::web`]。
#[derive(Debug, Serialize, utoipa::ToSchema)]
pub struct CommonResult<T> {
    pub code: i32,
    pub msg: String,
    pub data: Option<T>,
}

impl<T> CommonResult<T> {
    /// 对应 Java `CommonResult.success(data)`：`code` 为 0，`msg` 为空字符串。
    pub fn success(data: Option<T>) -> Self {
        Self {
            code: global::SUCCESS.code,
            msg: String::new(),
            data,
        }
    }
}

impl CommonResult<()> {
    /// 对应 Java `CommonResult.error(code, msg)`。
    pub(crate) fn error(code: i32, msg: String) -> Self {
        Self {
            code,
            msg,
            data: None,
        }
    }
}
