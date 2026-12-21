//! 站内信：模板、发送、消息，对应 Java `NotifyTemplateController`、`NotifyMessageController`、
//! `NotifyTemplateServiceImpl`、`NotifySendServiceImpl`、`NotifyMessageServiceImpl`。
//!
//! `system_notify_template` 忽略租户（`@TenantIgnore`），`system_notify_message` 按租户隔离。
//! Java 按编码缓存模板（`notify_template:{code}`，1 小时）；这里每次查库。

mod dto;
pub(crate) mod handler;
mod params;
mod service;

pub(crate) use handler::admin_router;
pub(crate) use service::{format_template_content, parse_template_content_params};
