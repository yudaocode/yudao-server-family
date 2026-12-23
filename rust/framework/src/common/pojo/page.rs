use serde::Serialize;

use crate::common::util::json::JsonLong;

/// Java `PageParam`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PageParam {
    pub page_no: u64,
    pub page_size: u64,
}

impl PageParam {
    /// Java `PageParam.PAGE_SIZE_NONE`（-1）：不分页、查全部。请求参数不会绑定出这个值（`pageSize`
    /// 校验 1..200），只由 [`PageParam::without_paging`] 设置。
    pub const PAGE_SIZE_NONE: u64 = 0;

    /// 导出接口在校验分页参数之后调用 `setPageSize(PAGE_SIZE_NONE)`，沿用分页查询的条件与排序查全部。
    pub fn without_paging(self) -> Self {
        Self {
            page_no: 1,
            page_size: Self::PAGE_SIZE_NONE,
        }
    }
}

impl Default for PageParam {
    fn default() -> Self {
        Self {
            page_no: 1,
            page_size: 10,
        }
    }
}

/// Java `PageResult<T>`：`{total, list}`。
#[derive(Debug, Serialize, utoipa::ToSchema)]
pub struct PageResult<T> {
    pub total: JsonLong,
    pub list: Vec<T>,
}

impl<T> PageResult<T> {
    pub fn new(list: Vec<T>, total: u64) -> Self {
        Self {
            total: JsonLong(i64::try_from(total).unwrap_or(i64::MAX)),
            list,
        }
    }

    pub fn empty() -> Self {
        Self::new(Vec::new(), 0)
    }

    pub fn map<U>(self, f: impl FnMut(T) -> U) -> PageResult<U> {
        PageResult {
            total: self.total,
            list: self.list.into_iter().map(f).collect(),
        }
    }
}
