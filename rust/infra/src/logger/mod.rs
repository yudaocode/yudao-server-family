//! API 访问日志与错误日志，对应 Java `ApiAccessLogController`、`ApiErrorLogController` 及其 service。

pub(crate) mod handler;
pub(crate) mod writer;

pub(crate) use handler::admin_router;
