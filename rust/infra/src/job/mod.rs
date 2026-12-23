//! 定时任务与执行日志，对应 Java `JobController`、`JobLogController`、`JobServiceImpl`、`JobLogServiceImpl`。
//!
//! `infra_job`、`infra_job_log` 忽略租户（Java `JobDO`、`JobLogDO` 标注 `@TenantIgnore`）。
//! Java 用 Quartz 调度；这里默认本地调度，可选 Redis 集群认领，见 [`scheduler`]。

pub(crate) mod clean;
mod cluster;
#[cfg(test)]
mod cluster_tests;
mod cron;
mod dto;
pub(crate) mod handler;
mod quartz;
pub(crate) mod scheduler;
mod service;

pub(crate) use handler::admin_router;
