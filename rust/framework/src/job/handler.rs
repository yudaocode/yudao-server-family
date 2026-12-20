//! 定时任务处理器接口 [`JobHandler`] 与处理器列表。

use std::sync::Arc;

use crate::Result;
use crate::security::BoxFuture;

/// 一个可调度的任务。返回的字符串写入 `infra_job_log.result`；返回错误时日志记为失败，
/// 并按任务的重试次数重试。
pub trait JobHandler: Send + Sync + 'static {
    /// 处理器名，对应 Java Bean 名。
    fn name(&self) -> &'static str;

    /// 执行任务，`param` 为 `infra_job.handler_param`。
    fn execute<'a>(&'a self, param: Option<&'a str>) -> BoxFuture<'a, Result<String>>;
}

/// 处理器清单。
pub type JobHandlers = Vec<Arc<dyn JobHandler>>;
