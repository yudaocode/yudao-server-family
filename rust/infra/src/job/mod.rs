//! 定时任务与执行日志，对应 Java `JobController`、`JobLogController`、`JobServiceImpl`、`JobLogServiceImpl`。
//!
//! `infra_job`、`infra_job_log` 忽略租户（Java `JobDO`、`JobLogDO` 标注 `@TenantIgnore`）。
//! Java 用 Quartz 调度；这里是进程内的单节点调度器，见 [`scheduler`]。

pub(crate) mod clean;
mod cron;
mod datetime;
mod dto;
mod handler;
pub(crate) mod scheduler;
mod service;

pub(crate) use handler::admin_router;
