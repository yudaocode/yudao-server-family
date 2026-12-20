//! 定时任务处理器，对应 Java `JobHandler`。
//!
//! 各业务模块实现 [`JobHandler`]，server 收集后交给 Infra 的调度器。处理器名对应 Java 的 Bean 名
//! （类名首字母小写，例如 `tokenCleanJob`），`infra_job.handler_name` 按它查找。

mod handler;

pub use handler::{JobHandler, JobHandlers};
