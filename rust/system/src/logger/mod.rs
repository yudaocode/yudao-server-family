//! 日志，对应 Java `controller.admin.logger`、`service.logger`。

mod dto;
pub(crate) mod handler;
pub(crate) mod login_log;
pub(crate) mod operate_log;

pub(crate) use handler::admin_router;
