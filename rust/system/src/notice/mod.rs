//! 通知公告，对应 Java `NoticeController`、`NoticeServiceImpl`。`system_notice` 按租户隔离，没有操作日志。

mod dto;
pub(crate) mod handler;
mod service;

pub(crate) use handler::admin_router;
