//! 字典类型，对应 Java `DictTypeController`、`DictTypeServiceImpl`、`DictTypeMapper`。

mod dto;
mod handler;
pub(crate) mod repo;
mod service;

pub(crate) use handler::admin_router;
