//! 字典数据，对应 Java `DictDataController`、`DictDataServiceImpl`、`DictDataMapper`。

mod dto;
mod handler;
pub(crate) mod repo;
pub(crate) mod service;

pub(crate) use handler::{admin_router, app_router};
